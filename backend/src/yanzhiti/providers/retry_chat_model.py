# -*- coding: utf-8 -*-
"""Retry wrapper for ChatModelBase instances.

Transparently retries LLM API calls on transient errors (rate-limit,
timeout, connection) with configurable exponential back-off.

Concurrency and rate-limit control (LLMRateLimiter):
- A global semaphore caps the number of concurrent in-flight LLM calls,
  preventing a burst of requests from hammering the upstream API.
- When a 429 is received every concurrent caller is paused for the same
  duration (plus per-caller jitter) before re-trying, eliminating the
  thundering-herd problem where multiple callers retry at the same instant.

Semaphore ownership rules:
- Non-streaming: __call__'s finally block always releases the slot
  (owns_semaphore stays True throughout).
- Streaming: ownership transfers to _consume_stream_with_slot the moment
  __call__ returns the generator.  owns_semaphore is set to False before
  the return so __call__'s finally skips the release.
  _consume_stream_with_slot releases after the first chunk arrives.
- Cancellation safety: the boolean flag `acquired` tracks whether the
  semaphore slot has actually been taken; the final block only releases
  when acquired is True, preventing a spurious release on CancelledError.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import dataclass
from typing import Any, AsyncGenerator

import jsonschema
from jsonschema.exceptions import ValidationError

from yanzhiticore.model import ChatModelBase
from yanzhiticore.model._model_response import ChatResponse
from yanzhiti.exceptions import (
    RateLimitExceededException,
)

from ..constant import (
    LLM_429_MAX_RETRIES,
    LLM_429_QUICK_FAIL,
    LLM_ACQUIRE_TIMEOUT,
    LLM_BACKOFF_BASE,
    LLM_BACKOFF_CAP,
    LLM_MAX_CONCURRENT,
    LLM_MAX_RETRIES,
    LLM_MAX_QPM,
    LLM_RATE_LIMIT_JITTER,
    LLM_RATE_LIMIT_PAUSE,
)
from .model_capability_cache import get_capability_cache
from .rate_limiter import LLMRateLimiter, get_rate_limiter

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504, 529}

_openai_retryable: tuple[type[Exception], ...] | None = None
_anthropic_retryable: tuple[type[Exception], ...] | None = None
_httpx_retryable: tuple[type[Exception], ...] | None = None


class _AcquireTimeoutError(RateLimitExceededException):
    """Raised when ``limiter.acquire()`` times out internally.

    Distinct from a real API 429 so the retry loop can identify it via
    ``isinstance`` and raise immediately without calling
    ``report_rate_limit()`` or attempting another retry.
    """


@dataclass(frozen=True, slots=True)
class RetryConfig:
    """Retry policy for transient LLM API failures."""

    enabled: bool = LLM_MAX_RETRIES > 0
    max_retries: int = max(LLM_MAX_RETRIES, 1)
    backoff_base: float = LLM_BACKOFF_BASE
    backoff_cap: float = LLM_BACKOFF_CAP


@dataclass(frozen=True, slots=True)
class RateLimitConfig:
    """Rate-limiting policy for LLM calls.

    Controls the global LLMRateLimiter singleton that caps concurrency and
    coordinates pauses when a 429 is received.  The singleton is initialised
    on the *first* call; subsequent callers share the same instance.

    Attributes:
        max_concurrent: Maximum concurrent in-flight LLM calls.
        max_qpm: Maximum queries per minute (sliding window). 0 = disabled.
        pause_seconds: Global pause duration (s) on a 429 response.
        jitter_range: Random jitter (s) added on top of the pause.
        acquire_timeout: Max seconds to wait for a slot before raising.
    """

    max_concurrent: int = LLM_MAX_CONCURRENT
    max_qpm: int = LLM_MAX_QPM
    pause_seconds: float = LLM_RATE_LIMIT_PAUSE
    jitter_range: float = LLM_RATE_LIMIT_JITTER
    acquire_timeout: float = LLM_ACQUIRE_TIMEOUT


def _get_openai_retryable() -> tuple[type[Exception], ...]:
    global _openai_retryable
    if _openai_retryable is None:
        try:
            import openai

            _openai_retryable = (
                openai.RateLimitError,
                openai.APITimeoutError,
                openai.APIConnectionError,
            )
        except ImportError:
            _openai_retryable = ()
    return _openai_retryable


def _get_anthropic_retryable() -> tuple[type[Exception], ...]:
    global _anthropic_retryable
    if _anthropic_retryable is None:
        try:
            import anthropic

            _anthropic_retryable = (
                anthropic.RateLimitError,
                anthropic.APITimeoutError,
                anthropic.APIConnectionError,
            )
        except ImportError:
            _anthropic_retryable = ()
    return _anthropic_retryable


def _get_httpx_retryable() -> tuple[type[Exception], ...]:
    global _httpx_retryable
    if _httpx_retryable is None:
        try:
            import httpx

            _httpx_retryable = (
                httpx.RemoteProtocolError,
                httpx.TimeoutException,
            )
        except ImportError:
            _httpx_retryable = ()
    return _httpx_retryable


def _is_retryable(exc: Exception) -> bool:
    """Return *True* if *exc* should trigger a retry."""
    retryable = (
        _get_openai_retryable()
        + _get_anthropic_retryable()
        + _get_httpx_retryable()
    )
    if retryable and isinstance(exc, retryable):
        return True

    status = getattr(exc, "status_code", None)
    if status is not None and status in RETRYABLE_STATUS_CODES:
        return True

    return False


def _is_rate_limit(exc: Exception) -> bool:
    """Return *True* if *exc* is specifically a 429 rate-limit error."""
    return getattr(exc, "status_code", None) == 429


def _is_missing_reasoning_content_error(exc: Exception) -> bool:
    """Return *True* if *exc* is a 400 about missing ``reasoning_content``.

    DeepSeek (and compatible providers) require every assistant message to
    carry ``reasoning_content`` when thinking mode is active.  When the
    conversation history was produced by a non-reasoning model, these
    fields are absent and the API rejects the request with a 400.
    """
    if getattr(exc, "status_code", None) != 400:
        return False
    return "reasoning_content" in str(exc)


def _inject_reasoning_content(
    args: tuple,
    kwargs: dict[str, Any],
) -> bool:
    """Add ``reasoning_content = " "`` to assistant messages that lack it.

    Modifies the formatted message dicts **in-place** so the subsequent
    retry sees the updated values.  Returns *True* when at least one
    message was patched.
    """
    messages: list[dict] | None = kwargs.get("messages")
    if messages is None and args:
        candidate = args[0]
        if isinstance(candidate, list):
            messages = candidate

    if not messages:
        return False

    modified = False
    for msg in messages:
        if (
            isinstance(msg, dict)
            and msg.get("role") == "assistant"
            and "reasoning_content" not in msg
        ):
            msg["reasoning_content"] = " "
            modified = True

    return modified


def _extract_retry_after(exc: Exception) -> float | None:
    """Parse the Retry-After header value (in seconds) from an exception.

    Handles both OpenAI and Anthropic SDK exception shapes, which expose
    headers either directly on the exception or on an attached response object.
    """
    headers = getattr(exc, "headers", None) or getattr(
        getattr(exc, "response", None),
        "headers",
        None,
    )
    if headers:
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
    return None


def _normalize_retry_config(retry_config: RetryConfig | None) -> RetryConfig:
    """Normalize externally supplied retry config into safe bounds."""
    if retry_config is None:
        return RetryConfig()
    normalized_backoff_base = max(0.1, retry_config.backoff_base)
    normalized_backoff_cap = max(
        0.5,
        retry_config.backoff_cap,
        normalized_backoff_base,
    )
    return RetryConfig(
        enabled=retry_config.enabled,
        max_retries=max(1, retry_config.max_retries),
        backoff_base=normalized_backoff_base,
        backoff_cap=normalized_backoff_cap,
    )


def _normalize_rate_limit_config(
    cfg: RateLimitConfig | None,
) -> RateLimitConfig:
    """Normalize externally supplied rate-limit config into safe bounds."""
    if cfg is None:
        return RateLimitConfig()
    return RateLimitConfig(
        max_concurrent=max(1, cfg.max_concurrent),
        max_qpm=max(0, cfg.max_qpm),
        pause_seconds=max(1.0, cfg.pause_seconds),
        jitter_range=max(0.0, cfg.jitter_range),
        acquire_timeout=max(10.0, cfg.acquire_timeout),
    )


def _compute_backoff(attempt: int, retry_config: RetryConfig) -> float:
    """Exponential back-off: base * 2^(attempt-1), capped."""
    return min(
        retry_config.backoff_cap,
        retry_config.backoff_base * (2 ** max(0, attempt - 1)),
    )


# ---------------------------------------------------------------------------
# Structured-output coercion
#
# agentscope's ``_call_api_with_structured_output`` runs
# ``jsonschema.validate(structured_output, structured_model)`` on the LLM
# result.  When the model over-generates a string field beyond its declared
# ``maxLength`` the validator raises ``ValidationError`` and the SSE stream
# is torn down — the user-visible symptom is "Answers have stopped".
#
# ``_coerce_structured_output`` performs a deterministic, schema-aware
# truncation pass so the result can be re-validated and the conversation
# continues instead of dying mid-stream.
# ---------------------------------------------------------------------------


def _coerce_node(node: Any, schema: Any, applied: list[str], path: str) -> Any:
    """Recursively coerce *node* against *schema*, returning the
    (possibly replaced) value.

    Only ``type: string`` fields with a declared ``maxLength`` are
    modified; dicts and lists are mutated in place.  The caller is
    responsible for passing a deep-copied instance so the original is
    never touched.
    """
    if not isinstance(schema, dict):
        return node

    node_type = schema.get("type")

    if node_type == "object" and isinstance(node, dict):
        properties = schema.get("properties") or {}
        for key, sub_schema in properties.items():
            if key in node:
                node[key] = _coerce_node(
                    node[key],
                    sub_schema,
                    applied,
                    f"{path}.{key}",
                )
        return node

    if node_type == "array" and isinstance(node, list):
        items_schema = schema.get("items")
        if isinstance(items_schema, dict):
            for i in range(len(node)):
                node[i] = _coerce_node(
                    node[i],
                    items_schema,
                    applied,
                    f"{path}[{i}]",
                )
        return node

    if node_type == "string" and isinstance(node, str):
        max_len = schema.get("maxLength")
        if (
            isinstance(max_len, int)
            and max_len >= 0
            and len(node) > max_len
        ):
            applied.append(
                f"{path}: truncated string {len(node)} -> {max_len}",
            )
            return node[:max_len]
        return node

    return node


def _coerce_structured_output(
    instance: Any,
    schema: Any,
) -> tuple[Any, list[str]]:
    """Return a deep-copied *instance* with over-long string fields
    truncated to their schema-declared ``maxLength``.

    The original *instance* is never mutated.  Returns a tuple of
    ``(coerced_instance, applied_descriptions)`` where
    ``applied_descriptions`` is empty when nothing needed fixing.
    """
    applied: list[str] = []
    coerced = copy.deepcopy(instance)
    coerced = _coerce_node(coerced, schema, applied, path="<root>")
    return coerced, applied


def _extract_structured_output_context(
    exc: ValidationError,
) -> tuple[Any, Any, Any]:
    """Walk *exc*'s traceback to recover agentscope's top-level
    structured-output locals.

    ``jsonschema.ValidationError`` only carries the *innermost* failing
    value (``exc.instance``) and schema (``exc.schema``) — not the
    top-level dict we need to repair.  agentscope's
    ``_call_api_with_structured_output`` validates with
    ``jsonschema.validate(structured_output, input_schema)`` and lets the
    error propagate, so the top-level ``structured_output`` and
    ``input_schema`` are still alive in that frame's locals.

    Returns ``(structured_output, schema, completed_response)`` or
    ``(None, None, None)`` when the frame cannot be found (e.g. the
    error did not come from agentscope, or agentscope's internals
    changed).  Callers MUST re-raise the original error in the latter
    case to avoid silent regressions.
    """
    tb = exc.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        if frame.f_code.co_name == "_call_api_with_structured_output":
            locals_ = frame.f_locals
            structured_output = locals_.get("structured_output")
            input_schema = locals_.get("input_schema")
            structured_model = locals_.get("structured_model")
            completed_response = locals_.get("completed_response")
            # agentscope derives input_schema from structured_model and
            # uses it for validation; prefer it but fall back to
            # structured_model when it is itself a dict.
            schema = input_schema
            if schema is None and isinstance(structured_model, dict):
                schema = structured_model
            if structured_output is not None and schema is not None:
                return structured_output, schema, completed_response
            # Frame matched but missing expected locals — keep walking.
            # agentscope's OpenAI-compatible model overrides
            # ``_call_api_with_structured_output`` and delegates to
            # ``super()``, so the traceback contains TWO same-named frames:
            # the override layer (no structured_output/input_schema locals)
            # wrapping the base-class layer (which owns them). Stopping at
            # the first match would miss the base-class locals and defeat
            # coercion for every OpenAI-compatible model (DeepSeek, Qwen,
            # etc.), reproducing the "Answers have stopped" symptom.
        tb = tb.tb_next
    return None, None, None


class RetryChatModel(ChatModelBase):
    """Transparent retry wrapper around any :class:`ChatModelBase`.

    The wrapper delegates every call to the underlying *inner* model and
    retries on transient errors with exponential back-off.  Streaming
    responses are also covered: if the stream fails mid-consumption the
    entire request is retried from scratch.

    A global LLMRateLimiter is consulted on every call to cap concurrency and
    to coordinate a shared pause across all callers when a 429 is received.
    """

    def __init__(
        self,
        inner: ChatModelBase,
        retry_config: RetryConfig | None = None,
        rate_limit_config: RateLimitConfig | None = None,
        free_fallback_models: list[str] | None = None,
    ) -> None:
        # agentscope 2.0 ChatModelBase requires credential/model/parameters;
        # forward the inner wrapper's own values so attribute access stays
        # transparent.
        super().__init__(
            credential=getattr(inner, "credential", None),
            model=getattr(inner, "model", "unknown"),
            parameters=getattr(inner, "parameters", None)
            or ChatModelBase.Parameters(),
            stream=getattr(inner, "stream", True),
            context_size=getattr(inner, "context_size", 32768),
        )
        self._inner = inner
        self._retry_config = _normalize_retry_config(retry_config)
        self._rate_limit_config = _normalize_rate_limit_config(
            rate_limit_config,
        )
        # Ordered list of sibling free models (same provider) to try when
        # the primary free model is rate-limited (429) / rotates / errors.
        # Built from OpenCodeProvider.free_fallback_chain() at construction.
        self._free_fallback_models = list(free_fallback_models or [])

    def _maybe_switch_free_fallback(self, state: dict) -> bool:
        """Try the next sibling free model when the current one fails.

        ``state`` is a per-call mutable dict.  On the first call it primes
        ``state["remaining"]`` from ``self._free_fallback_models`` (dropping
        the already-tried primary).  When a candidate is available it
        mutates ``self._inner.model`` to the next model, records it in
        ``state["tried"]`` and returns ``True`` so the caller can retry
        immediately without consuming its retry budget.  Returns ``False``
        when the chain is exhausted.
        """
        if not getattr(self, "_free_fallback_models", []):
            return False
        if not state.get("_primed"):
            primary = self._inner.model
            state["tried"] = [primary]
            state["remaining"] = [
                m for m in self._free_fallback_models if m != primary
            ]
            state["_primed"] = True
        if not state.get("remaining"):
            return False
        next_model = state["remaining"].pop(0)
        self._inner.model = next_model
        state["tried"].append(next_model)
        logger.warning(
            "Free model '%s' failed; falling back to sibling free model "
            "'%s' (chain so far: %s)",
            state["tried"][0],
            next_model,
            state["tried"],
        )
        return True

    # Expose the real model's class so that formatter mapping keeps working
    # when code inspects ``model.__class__`` after wrapping.
    @property
    def inner_class(self) -> type:
        return self._inner.__class__

    @property
    def model_key(self) -> str:
        """Stable key for the underlying model: ``provider_id:model_name``."""
        provider_id = getattr(self._inner, "_provider_id", None)
        name = self._inner.model
        return f"{provider_id}:{name}" if provider_id else name

    @staticmethod
    async def _handle_rate_limit_exc(
        exc: Exception,
        limiter: LLMRateLimiter,
    ) -> None:
        """Inspect *exc* and update the rate limiter accordingly.

        - Internal acquire timeout (``_AcquireTimeoutError``): re-raise as-is;
          no report, no retry.
        - Retryable API 429 with Retry-After > ``MAX_PAUSE_SECONDS``: re-raise
          immediately — retrying after the capped pause would just get another
          429 (e.g. Anthropic FreeUsageLimitError with Retry-After: 51496 s).
        - Normal 429: call ``report_rate_limit()`` to set the per-model pause.
        """
        if isinstance(exc, _AcquireTimeoutError):
            raise exc
        if _is_retryable(exc) and _is_rate_limit(exc):
            retry_after = _extract_retry_after(exc)
            if (
                retry_after is not None
                and retry_after > LLMRateLimiter.MAX_PAUSE_SECONDS
            ):
                raise exc
            await limiter.report_rate_limit(retry_after)

    @staticmethod
    def _is_429_quick_fail_mode(exc: Exception) -> bool:
        """True when *exc* is a provider 429 and the fast-fail safeguard is on.

        In this mode a 429 must NOT broadcast a global pause to the rest of
        the fleet (that is what made the agent silently hang).  Callers skip
        :meth:`_handle_rate_limit_exc` and its ``report_rate_limit`` side
        effect, while still honouring a tiny dedicated retry budget.
        """
        return LLM_429_QUICK_FAIL and _is_rate_limit(exc)

    @staticmethod
    def _429_quick_fail_exhausted(exc: Exception, attempt: int) -> bool:
        """True when the dedicated 429 retry budget is used up.

        *attempt* counts from 1; ``LLM_429_MAX_RETRIES`` is the number of
        *additional* retries allowed after the first 429.  ``0`` => fail on
        the first 429.  Returns False unless the fast-fail safeguard is on and
        *exc* is a 429.
        """
        return (
            LLM_429_QUICK_FAIL
            and _is_rate_limit(exc)
            and attempt > LLM_429_MAX_RETRIES
        )

    async def _consume_stream_with_slot(
        self,
        stream: AsyncGenerator[ChatResponse, None],
        limiter: LLMRateLimiter,
        acquired_at: float,
    ) -> AsyncGenerator[ChatResponse, None]:
        """Yield all chunks from *stream*, managing the semaphore slot
        lifecycle.

        Releases the semaphore slot after the first chunk arrives — once the
        API starts streaming the request has been accepted and will not be
        rate-limited mid-flight, so holding the slot for the full streaming
        duration would unnecessarily starve other callers.

        Always closes *stream* on completion or error.  Any exception raised
        during iteration propagates to the caller's ``async for`` loop
        (i.e. _wrap_stream), which handles retry decisions.  The exception
        does not propagate to the final consumer unless all retries are
        exhausted.

        Args:
            acquired_at: Timestamp from ``limiter.acquire()``, forwarded to
                ``on_success()`` so only stale pauses are cleared.
        """
        first_chunk = True
        try:
            async for chunk in stream:
                if first_chunk:
                    first_chunk = False
                    # return the slot once the API starts delivering
                    limiter.release()
                    # streaming success: clear any stale 429 pause so
                    # subsequent callers (including user chats) are not
                    # held back by a pause set by a background task.
                    await limiter.on_success(acquired_at)
                yield chunk
        finally:
            await stream.aclose()
            if first_chunk:
                # Stream failed before producing any chunk;
                # slot not yet released.
                limiter.release()

    async def generate_structured_output(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        try:
            return await self._inner.generate_structured_output(*args, **kwargs)
        except ValidationError as exc:
            # agentscope validates the LLM's structured output against the
            # caller-supplied schema and raises ``ValidationError`` when a
            # field violates a constraint (most commonly ``maxLength`` on a
            # string field such as ``task_overview``).  Left untreated this
            # tears down the SSE stream — the user-visible "Answers have
            # stopped" symptom.  Attempt a deterministic truncation pass
            # and re-validate; if it still fails, re-raise the *original*
            # error so callers see the real cause.
            structured_output, schema, completed_response = (
                _extract_structured_output_context(exc)
            )
            if structured_output is None or schema is None:
                # Cannot recover safely — propagate the original error so
                # the failure surface stays identical to the unpatched
                # behaviour (no silent regression).
                raise
            coerced, applied = _coerce_structured_output(
                structured_output,
                schema,
            )
            if not applied:
                raise
            try:
                jsonschema.validate(coerced, schema)
            except ValidationError:
                raise exc
            logger.warning(
                "LLM structured output violated schema; applied %d "
                "auto-fix(es): %s",
                len(applied),
                applied,
            )
            # Reconstruct a StructuredResponse with the coerced content so
            # the caller (e.g. _compress_context_impl) can proceed.  Only
            # forward id/created_at/usage when completed_response is
            # available; otherwise let StructuredResponse's defaults apply.
            from yanzhiticore.model._model_response import StructuredResponse

            sr_kwargs: dict[str, Any] = {"content": coerced}
            if completed_response is not None:
                for attr in ("id", "created_at", "usage"):
                    val = getattr(completed_response, attr, None)
                    if val is not None:
                        sr_kwargs[attr] = val
            return StructuredResponse(**sr_kwargs)

    async def __call__(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> ChatResponse | AsyncGenerator[ChatResponse, None]:
        cache = get_capability_cache()
        key = self.model_key

        if cache.get(key, "needs_reasoning_content", False):
            _inject_reasoning_content(args, kwargs)

        # Each model gets its own rate limiter keyed by
        # "provider_id:model_name" so that a 429 on one model (e.g. from a
        # dream/cron task) cannot stall user chats on a different provider.
        limiter = await get_rate_limiter(
            limiter_key=self.model_key,
            max_concurrent=self._rate_limit_config.max_concurrent,
            max_qpm=self._rate_limit_config.max_qpm,
            default_pause_seconds=self._rate_limit_config.pause_seconds,
            jitter_range=self._rate_limit_config.jitter_range,
        )

        retries = (
            self._retry_config.max_retries if self._retry_config.enabled else 0
        )
        attempts = retries + 1
        last_exc: Exception | None = None
        # Per-call state for the free-model fallback chain (OpenCode free
        # models rotate / rate-limit; if one fails we try a sibling).
        fb_state: dict = {"_primed": False}

        for attempt in range(1, attempts + 1):
            # Acquire a semaphore slot, with a timeout to prevent
            # indefinite blocking. `acquired` tracks whether the slot was
            # taken so the final block can skip the release on
            # CancelledError (slot was never acquired).
            acquired = False
            owns_semaphore = True
            acquired_at: float = 0.0
            try:
                try:
                    acquired_at = await asyncio.wait_for(
                        limiter.acquire(),
                        timeout=self._rate_limit_config.acquire_timeout,
                    )
                    acquired = True
                except asyncio.TimeoutError as exc:
                    # Internal acquire timeout — NOT an API 429.
                    # _AcquireTimeoutError is a typed subclass so the outer
                    # handler can use isinstance() instead of a sentinel attr.
                    raise _AcquireTimeoutError(
                        operation="LLM execution",
                        retry_after=int(
                            self._rate_limit_config.acquire_timeout,
                        ),
                        details={
                            "reason": "Timed out waiting for execution slot",
                        },
                    ) from exc

                try:
                    result = await self._inner(*args, **kwargs)
                except Exception as inner_exc:
                    if not (
                        _is_missing_reasoning_content_error(inner_exc)
                        and _inject_reasoning_content(args, kwargs)
                    ):
                        raise
                    cache.learn(key, "needs_reasoning_content", True)
                    logger.warning(
                        "Thinking-mode model requires reasoning_content "
                        "on every assistant message. Injecting empty "
                        "values and retrying (learned for future calls).",
                    )
                    result = await self._inner(*args, **kwargs)

                if isinstance(result, AsyncGenerator):
                    # Transfer semaphore ownership to _wrap_stream, which uses
                    # _consume_stream_with_slot internally and handles
                    # retries on stream failure.
                    owns_semaphore = False
                    return self._wrap_stream(
                        result,
                        args,
                        kwargs,
                        attempt,
                        attempts,
                        limiter,
                        acquired_at,
                        fb_state,
                    )

                # Non-streaming success: clear any stale rate-limit pause so
                # subsequent callers are not held back by a pause set by an
                # unrelated background task (e.g. dream/cron 429).
                await limiter.on_success(acquired_at)
                return result

            except Exception as exc:
                last_exc = exc

                # Free-model rotation / 429 → switch to a sibling free model
                # BEFORE any quick-fail / backoff, so an OpenCode free model
                # that rate-limits or rotates does not take down the request.
                # Does not consume the retry budget (chain exhaustion falls
                # through to the normal quick-fail / backoff paths below).
                if (
                    self._is_429_quick_fail_mode(exc)
                    or _is_rate_limit(exc)
                    or _is_retryable(exc)
                ) and self._maybe_switch_free_fallback(fb_state):
                    continue

                if self._429_quick_fail_exhausted(exc, attempt):
                    # Fast-fail: do NOT broadcast a global pause (which would
                    # silently hang the whole fleet) — just surface the quota
                    # error so the agent stream fails fast instead of stalling.
                    logger.warning(
                        "LLM call failed with provider 429 "
                        "(attempt %d/%d); fast-failing instead of backing off "
                        "or pausing the fleet (LLM_429_QUICK_FAIL=True). "
                        "error=%s",
                        attempt,
                        attempts,
                        type(exc).__name__,
                    )
                    raise

                if self._is_429_quick_fail_mode(exc):
                    # 429 under the safeguard but still within the tiny retry
                    # budget: retry with back-off WITHOUT reporting a global
                    # pause.
                    pass
                else:
                    await self._handle_rate_limit_exc(exc, limiter)

                if not _is_retryable(exc) or attempt >= attempts:
                    raise

                # Free-model rotation / 429 → switch to a sibling free model
                # without consuming the retry budget (OpenCode free models
                # rotate on/off and rate-limit).  Retry immediately, no backoff.
                if (
                    self._is_429_quick_fail_mode(exc)
                    or _is_rate_limit(exc)
                    or _is_retryable(exc)
                ) and self._maybe_switch_free_fallback(fb_state):
                    # self._inner.model has been switched; retry right away.
                    continue

                delay = _compute_backoff(attempt, self._retry_config)
                logger.warning(
                    "LLM call failed (attempt %d/%d): %s. "
                    "Retrying in %.1fs ...",
                    attempt,
                    attempts,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)

            finally:
                if owns_semaphore and acquired:
                    limiter.release()

        # Should be unreachable, but satisfies the type-checker.
        raise last_exc  # type: ignore[misc]

    # pylint: disable=too-many-branches
    async def _wrap_stream(
        self,
        stream: AsyncGenerator[ChatResponse, None],
        call_args: tuple,
        call_kwargs: dict,
        current_attempt: int,
        max_attempts: int,
        limiter: LLMRateLimiter,
        acquired_at: float = 0.0,
        fb_state: dict | None = None,
    ) -> AsyncGenerator[ChatResponse, None]:
        """Yield chunks from *stream*; on transient failure, retry the full
        request and yield from the new stream instead.

        Args:
            acquired_at: Timestamp from ``limiter.acquire()``, forwarded to
                ``on_success()`` so stale pauses are cleared but fresh ones
                (set by a concurrent 429 after this call acquired) are kept.
            fb_state: Per-call free-model fallback state shared with the
                calling ``__call__`` loop so stream and non-stream failures
                advance along the same sibling-model chain.
        """
        if fb_state is None:
            fb_state = {"_primed": False}
        try:
            async for chunk in self._consume_stream_with_slot(
                stream,
                limiter,
                acquired_at,
            ):
                yield chunk
            return  # stream completed without error
        except Exception as failed_exc:
            # Free-model fallback: switch to a sibling free model on 429 /
            # rotation BEFORE quick-fail, so a free model that rate-limits
            # does not kill the request. After switching, fall through to the
            # retry loop below which re-attempts with the new model.
            if (
                self._is_429_quick_fail_mode(failed_exc)
                or _is_rate_limit(failed_exc)
                or _is_retryable(failed_exc)
            ) and self._maybe_switch_free_fallback(fb_state):
                logger.warning(
                    "Stream primary free model failed; will retry with "
                    "switched sibling free model '%s'",
                    self._inner.model,
                )

            if self._429_quick_fail_exhausted(failed_exc, current_attempt):
                # Fast-fail: surface the quota error without broadcasting a
                # global pause that would silently hang the whole fleet.
                logger.warning(
                    "LLM stream failed with provider 429 "
                    "(attempt %d/%d); fast-failing instead of backing off or "
                    "pausing the fleet (LLM_429_QUICK_FAIL=True). error=%s",
                    current_attempt,
                    max_attempts,
                    type(failed_exc).__name__,
                )
                raise failed_exc

            if _is_retryable(failed_exc) and _is_rate_limit(failed_exc):
                if not self._is_429_quick_fail_mode(failed_exc):
                    await limiter.report_rate_limit(
                        _extract_retry_after(failed_exc),
                    )

            if (
                not _is_retryable(failed_exc)
                or current_attempt >= max_attempts
            ):
                raise failed_exc

            # Free-model rotation / 429 → switch to a sibling free model
            # without consuming the retry budget. After switching, fall
            # through to the retry loop below which will re-attempt with the
            # new model.
            if (
                self._is_429_quick_fail_mode(failed_exc)
                or _is_rate_limit(failed_exc)
                or _is_retryable(failed_exc)
            ) and self._maybe_switch_free_fallback(fb_state):
                logger.warning(
                    "Stream primary free model failed; will retry with "
                    "switched sibling free model '%s'",
                    self._inner.model,
                )

            delay = _compute_backoff(current_attempt, self._retry_config)
            logger.warning(
                "LLM stream failed (attempt %d/%d): %s. Retrying in %.1fs ...",
                current_attempt,
                max_attempts,
                failed_exc,
                delay,
            )
            await asyncio.sleep(delay)

        # Retry loop for stream failures
        for attempt in range(current_attempt + 1, max_attempts + 1):
            acquired = False
            owns_semaphore = True
            retry_acquired_at: float = 0.0
            try:
                try:
                    retry_acquired_at = await asyncio.wait_for(
                        limiter.acquire(),
                        timeout=self._rate_limit_config.acquire_timeout,
                    )
                    acquired = True
                except asyncio.TimeoutError as exc:
                    raise _AcquireTimeoutError(
                        operation="LLM execution (stream retry)",
                        retry_after=int(
                            self._rate_limit_config.acquire_timeout,
                        ),
                        details={
                            "reason": "Timed out waiting for execution slot",
                        },
                    ) from exc

                result = await self._inner(*call_args, **call_kwargs)

                if isinstance(result, AsyncGenerator):
                    owns_semaphore = False
                    try:
                        async for chunk in self._consume_stream_with_slot(
                            result,
                            limiter,
                            retry_acquired_at,
                        ):
                            yield chunk
                        return  # stream completed without error
                    except Exception as retry_failed:
                        # Free-model fallback before quick-fail (same as the
                        # primary-path logic): a sibling free model may not be
                        # rate-limited, so switch and retry without burning the
                        # budget.
                        if (
                            self._is_429_quick_fail_mode(retry_failed)
                            or _is_rate_limit(retry_failed)
                            or _is_retryable(retry_failed)
                        ) and self._maybe_switch_free_fallback(fb_state):
                            continue

                        if self._429_quick_fail_exhausted(
                            retry_failed, attempt
                        ):
                            logger.warning(
                                "LLM stream retry failed with provider 429 "
                                "(attempt %d/%d); fast-failing instead of "
                                "backing off or pausing the fleet "
                                "(LLM_429_QUICK_FAIL=True). error=%s",
                                attempt,
                                max_attempts,
                                type(retry_failed).__name__,
                            )
                            raise retry_failed

                        if _is_retryable(retry_failed) and _is_rate_limit(
                            retry_failed,
                        ):
                            if not self._is_429_quick_fail_mode(
                                retry_failed
                            ):
                                await limiter.report_rate_limit(
                                    _extract_retry_after(retry_failed),
                                )
                        if (
                            not _is_retryable(retry_failed)
                            or attempt >= max_attempts
                        ):
                            raise retry_failed
                        retry_delay = _compute_backoff(
                            attempt,
                            self._retry_config,
                        )
                        logger.warning(
                            "LLM stream retry failed (attempt %d/%d): %s. "
                            "Retrying in %.1fs ...",
                            attempt,
                            max_attempts,
                            retry_failed,
                            retry_delay,
                        )
                        await asyncio.sleep(retry_delay)
                else:
                    yield result
                    return

            except Exception as retry_exc:
                if _is_retryable(retry_exc) and _is_rate_limit(retry_exc):
                    await limiter.report_rate_limit(
                        _extract_retry_after(retry_exc),
                    )
                # Free-model fallback: switch to a sibling free model on
                # 429 / retryable error without consuming the retry budget.
                if (
                    self._is_429_quick_fail_mode(retry_exc)
                    or _is_rate_limit(retry_exc)
                    or _is_retryable(retry_exc)
                ) and self._maybe_switch_free_fallback(fb_state):
                    continue  # model switched; retry immediately
                if not _is_retryable(retry_exc) or attempt >= max_attempts:
                    raise
                retry_delay = _compute_backoff(attempt, self._retry_config)
                logger.warning(
                    "LLM stream retry failed (attempt %d/%d): %s. "
                    "Retrying in %.1fs ...",
                    attempt,
                    max_attempts,
                    retry_exc,
                    retry_delay,
                )
                await asyncio.sleep(retry_delay)

            finally:
                if owns_semaphore and acquired:
                    limiter.release()
