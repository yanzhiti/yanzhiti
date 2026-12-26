# -*- coding: utf-8 -*-
"""An OpenAI provider implementation."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import time
from typing import TYPE_CHECKING, Any, List

from yanzhiticore.model import ChatModelBase
from openai import APIError
from pydantic import Field
from yanzhiti.providers.provider import ModelInfo, Provider
from .capping_formatter import _CappingOpenAIFormatter
from .capping_formatter import MAX_INLINE_MEDIA_BYTES

if TYPE_CHECKING:
    from yanzhiti.providers.multimodal_prober import ProbeResult

logger = logging.getLogger(__name__)

DASHSCOPE_BASE_URLS = (
    "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    "https://dashscope-us.aliyuncs.com/compatible-mode/v1",
)
CODING_DASHSCOPE_BASE_URL = "https://coding.dashscope.aliyuncs.com/v1"
TOKEN_PLAN_BASE_URL = (
    "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
)

if os.environ.get("LANGFUSE_SECRET_KEY") and importlib.util.find_spec(
    "langfuse",
):
    from langfuse.openai import AsyncOpenAI  # type: ignore[import]
else:
    if os.environ.get("LANGFUSE_SECRET_KEY"):
        logger.warning(
            "LANGFUSE_SECRET_KEY is set but langfuse is not installed; "
            "install with `pip install langfuse` to enable tracing",
        )
    from openai import AsyncOpenAI  # pylint: disable=ungrouped-imports


class OpenAIProvider(Provider):
    """Provider implementation for OpenAI API and compatible endpoints."""

    max_inline_media_bytes: int = Field(
        default=MAX_INLINE_MEDIA_BYTES,
        ge=0,
        description=(
            "Maximum size (in bytes) of a local media file inlined as "
            "base64 into the model request body. Media above this is "
            "replaced with a text placeholder to avoid oversized requests "
            "when large files (e.g. generated videos) persist in "
            "conversation history. 0 disables capping."
        ),
    )

    def _build_default_headers(self) -> dict:
        return dict(self.custom_headers) if self.custom_headers else {}

    def _client(
        self,
        timeout: float = 30,
        max_retries: int = 2,
    ) -> AsyncOpenAI:
        # Handle anonymous providers with empty API key
        api_key = self.api_key
        if not self.require_api_key and not api_key:
            # Note: Use empty string for anonymous access
            # Some providers like OpenCode reject "not-needed" placeholder
            api_key = ""  # Empty string for anonymous access

        kwargs: dict = {
            "base_url": self.base_url,
            "api_key": api_key,
            "timeout": timeout,
            "max_retries": max_retries,
        }
        headers = self._build_default_headers()
        if headers:
            kwargs["default_headers"] = headers
        return AsyncOpenAI(**kwargs)

    @staticmethod
    def _normalize_models_payload(payload: Any) -> List[ModelInfo]:
        models: List[ModelInfo] = []
        rows = getattr(payload, "data", [])
        for row in rows or []:
            model_id = str(getattr(row, "id", "") or "").strip()
            if not model_id:
                continue
            model_name = (
                str(getattr(row, "name", "") or model_id).strip() or model_id
            )
            models.append(ModelInfo(id=model_id, name=model_name))

        deduped: List[ModelInfo] = []
        seen: set[str] = set()
        for model in models:
            if model.id in seen:
                continue
            seen.add(model.id)
            deduped.append(model)
        return deduped

    async def check_connection(self, timeout: float = 30) -> tuple[bool, str]:
        """Check if OpenAI provider is reachable with current configuration."""
        client = self._client()
        try:
            await client.models.list(timeout=timeout)
            return True, ""
        except APIError:
            return False, f"API error when connecting to `{self.base_url}`"
        except Exception:
            return (
                False,
                f"Unknown exception when connecting to `{self.base_url}`",
            )

    async def fetch_models(self, timeout: float = 30) -> List[ModelInfo]:
        """Fetch available models."""
        try:
            client = self._client(timeout=timeout)
            payload = await client.models.list(timeout=timeout)
            models = self._normalize_models_payload(payload)
            return models
        except APIError:
            return []
        except Exception:
            return []

    async def check_model_connection(
        self,
        model_id: str,
        timeout: float = 30,
    ) -> tuple[bool, str]:
        """Check if a specific model is reachable/usable"""
        model_id = (model_id or "").strip()
        if not model_id:
            return False, "Empty model ID"

        try:
            client = self._client(timeout=timeout)
            res = await client.chat.completions.create(
                model=model_id,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": "ping",
                            },
                        ],
                    },
                ],
                timeout=timeout,
                max_tokens=20,
                stream=True,
            )
            # consume the stream to ensure the model is actually responsive
            async for _ in res:
                break
            return True, ""
        except APIError:
            return False, f"API error when connecting to model '{model_id}'"
        except Exception:
            return (
                False,
                f"Unknown exception when connecting to model '{model_id}'",
            )

    def get_chat_model_instance(self, model_id: str) -> ChatModelBase:
        from yanzhiticore.credential._openai import OpenAICredential
        from yanzhiticore.model import OpenAIChatModel

        from .openai_chat_model_compat import OpenAIChatModelCompat

        # Handle anonymous providers with empty API key
        api_key = self.api_key
        if not self.require_api_key and not api_key:
            # Note: Use empty string for anonymous access
            # Some providers like OpenCode reject "not-needed" placeholder
            api_key = ""  # Empty string for anonymous access

        credential = OpenAICredential(
            id=f"yanzhiti-{self.id}",
            api_key=api_key,
            base_url=self.base_url,
        )

        # Platform-specific headers injected per-request via extra_headers.
        merged_headers = self._build_default_headers()
        dashscope_meta = json.dumps(
            {
                "agentType": "YanZhiTi",
                "deployType": "UnKnown",
                "moduleCode": "model",
                "agentCode": "UnKnown",
            },
            ensure_ascii=False,
        )
        if self.base_url in DASHSCOPE_BASE_URLS:
            merged_headers["x-dashscope-agentapp"] = dashscope_meta
        elif self.base_url in (CODING_DASHSCOPE_BASE_URL, TOKEN_PLAN_BASE_URL):
            merged_headers["X-DashScope-Cdpl"] = dashscope_meta

        gen_kwargs = self.get_effective_generate_kwargs(model_id)
        parameters = OpenAIChatModel.Parameters(
            max_tokens=gen_kwargs.pop("max_tokens", None),
            temperature=gen_kwargs.pop("temperature", None),
            top_p=gen_kwargs.pop("top_p", None),
        )

        return OpenAIChatModelCompat(
            credential=credential,
            model=model_id,
            parameters=parameters,
            stream=True,
            default_headers=merged_headers or None,
            extra_generate_kwargs=gen_kwargs or None,
            context_size=self._get_context_size(model_id),
            formatter=_CappingOpenAIFormatter(
                max_bytes=self.max_inline_media_bytes,
            ),
        )

    async def probe_model_multimodal(
        self,
        model_id: str,
        timeout: float = 60,
        image_only: bool = False,
    ) -> ProbeResult:
        """Probe multimodal support via OpenAI-compatible API."""
        from .multimodal_prober import ProbeResult

        img_ok, img_msg = await self._probe_image_support(
            model_id,
            timeout,
        )
        # Skip video probe when image probe already failed: a model
        # that cannot perceive images will not perceive video either,
        # and some text-only models (e.g. qwen3-max) may randomly
        # guess the correct color keyword, causing false positives.
        if not img_ok:
            return ProbeResult(
                supports_image=False,
                supports_video=False,
                image_message=img_msg,
                video_message="Skipped: image probe failed",
            )
        if image_only:
            return ProbeResult(
                supports_image=img_ok,
                supports_video=False,
                image_message=img_msg,
                video_message="Skipped: image_only=True",
            )
        vid_ok, vid_msg = await self._probe_video_support(
            model_id,
            timeout,
        )
        return ProbeResult(
            supports_image=img_ok,
            supports_video=vid_ok,
            image_message=img_msg,
            video_message=vid_msg,
        )

    async def _probe_image_support(
        self,
        model_id: str,
        timeout: float = 15,
    ) -> tuple[bool, str]:
        """Probe image support by sending a solid-red 16x16 PNG.

        Uses a two-stage check:
        1. If the API rejects the request (400 / media-keyword error)
           → not supported.
        2. If accepted, verify the model can *actually perceive* the
           image content via a semantic check
           (see ``evaluate_image_probe_answer``).

        Why a semantic check is necessary:
            Some models (e.g. qwen3-max via OpenAI-compatible API) silently
            accept image payloads without returning an error, yet they do NOT
            actually process the image — they simply ignore it and respond to
            the text prompt only.  A pure "did the API error?" check would
            produce false positives for these models.  The semantic check
            (asking for the dominant color and verifying the answer) catches
            this class of silent failures.
        """
        from .multimodal_prober import (
            _PROBE_IMAGE_B64,
            _IMAGE_PROBE_PROMPT,
            _is_media_keyword_error,
            evaluate_image_probe_answer,
        )

        logger.info(
            "Image probe start: model=%s url=%s",
            model_id,
            self.base_url,
        )
        start_time = time.monotonic()
        # 探针是一次性能力探测：超时即失败，绝对不能重试（openai SDK
        # 默认 max_retries=2 会把 60s 超时放大成 ~180s 挂起，期间占着
        # 本地推理服务的唯一 slot，把真正的聊天请求堵死）。同时把超时
        # 封顶到 20s，纯文本模型 20s 足以判定，避免长挂起。
        client = self._client(timeout=min(timeout, 20), max_retries=0)
        try:
            res = await client.chat.completions.create(
                model=model_id,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": (
                                        "data:image/png;base64,"
                                        f"{_PROBE_IMAGE_B64}"
                                    ),
                                },
                            },
                            {
                                "type": "text",
                                "text": _IMAGE_PROBE_PROMPT,
                            },
                        ],
                    },
                ],
                max_tokens=200,
                timeout=timeout,
            )
            answer = (res.choices[0].message.content or "").lower().strip()
            reasoning = ""
            msg = res.choices[0].message
            if hasattr(msg, "reasoning_content") and msg.reasoning_content:
                reasoning = msg.reasoning_content.lower()
            return evaluate_image_probe_answer(
                answer,
                model_id,
                start_time,
                reasoning,
            )
        except APIError as e:
            elapsed = time.monotonic() - start_time
            logger.warning(
                "Image probe error: model=%s type=%s msg=%s %.2fs",
                model_id,
                type(e).__name__,
                e,
                elapsed,
            )
            # 400 or media-keyword error → definitive rejection.
            # Other API errors are inconclusive (could be transient).
            # Use getattr because APITimeoutError lacks status_code.
            status = getattr(e, "status_code", None)
            if status == 400 or _is_media_keyword_error(e):
                return False, f"Image not supported: {e}"
            return False, f"Probe inconclusive: {e}"
        except Exception as e:
            elapsed = time.monotonic() - start_time
            logger.warning(
                "Image probe error: model=%s type=%s msg=%s %.2fs",
                model_id,
                type(e).__name__,
                e,
                elapsed,
            )
            return False, f"Probe failed: {e}"

    async def _probe_video_support(
        self,
        model_id: str,
        timeout: float = 30,
    ) -> tuple[bool, str]:
        """Probe video support with automatic format fallback."""
        from .multimodal_prober import (
            _PROBE_VIDEO_B64,
            _PROBE_VIDEO_URL,
        )

        logger.info(
            "Video probe start: model=%s url=%s",
            model_id,
            self.base_url,
        )
        start_time = time.monotonic()
        video_urls = [
            f"data:video/mp4;base64,{_PROBE_VIDEO_B64}",
            _PROBE_VIDEO_URL,
        ]
        last_error_msg = ""
        for video_url in video_urls:
            result = await self._try_video_url(
                model_id,
                video_url,
                timeout,
                start_time=start_time,
            )
            if result is not None:
                return result
            last_error_msg = f"format rejected for {video_url}"
        elapsed = time.monotonic() - start_time
        logger.info(
            "Video probe done: model=%s result=False %.2fs",
            model_id,
            elapsed,
        )
        return False, f"Video not supported: {last_error_msg}"

    async def _try_video_url(
        self,
        model_id: str,
        video_url: str,
        timeout: float,
        *,
        start_time: float,
    ) -> tuple[bool, str] | None:
        """Try a single video URL format. Return None to try next."""
        from .multimodal_prober import (
            _PROBE_VIDEO_URL,
            _is_media_keyword_error,
        )

        is_http = video_url == _PROBE_VIDEO_URL
        req_timeout = timeout * 3 if is_http else timeout
        client = self._client(timeout=req_timeout, max_retries=0)
        try:
            res = await client.chat.completions.create(
                model=model_id,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "video_url",
                                "video_url": {"url": video_url},
                            },
                            {
                                "type": "text",
                                "text": (
                                    "What is the single dominant "
                                    "color shown in this video? "
                                    "Reply with ONLY the color "
                                    "name, nothing else."
                                ),
                            },
                        ],
                    },
                ],
                max_tokens=200,
                timeout=req_timeout,
            )
            return self._evaluate_video_response(
                res,
                model_id,
                start_time,
                is_http,
            )
        except APIError as e:
            status = getattr(e, "status_code", None)
            # 400 means this specific video format was rejected, but the
            # model might accept a different format — return None to let
            # the caller try the next URL in the fallback list.
            if status == 400:
                logger.debug(
                    "Video probe format rejected (400): %s",
                    e,
                )
                return None
            elapsed = time.monotonic() - start_time
            # If the error message contains media-related keywords
            # (e.g. "video", "vision"), it's a definitive rejection.
            is_kw = _is_media_keyword_error(e)
            label = "not supported" if is_kw else "inconclusive"
            logger.warning(
                "Video probe error: model=%s type=%s msg=%s %.2fs",
                model_id,
                type(e).__name__,
                e,
                elapsed,
            )
            return False, f"Video {label}: {e}"
        except Exception as e:
            elapsed = time.monotonic() - start_time
            logger.warning(
                "Video probe error: model=%s type=%s msg=%s %.2fs",
                model_id,
                type(e).__name__,
                e,
                elapsed,
            )
            return False, f"Probe failed: {e}"

    @staticmethod
    def _evaluate_video_response(
        res,
        model_id: str,
        start_time: float,
        is_http: bool,
    ) -> tuple[bool, str]:
        """Evaluate video probe response.

        Detection criteria:
            The probe video is a solid-blue 64×64 H.264 MP4.  We ask
            "What is the single dominant color?" and check for "blue"
            or "蓝" in the reply or reasoning_content.

            Special case for HTTP URL probes: if the model returns any
            non-empty answer (even without "blue"), we accept it as
            supported.  The HTTP URL points to an external video whose
            content we do not control (not the blue probe video), so
            colour-matching is impossible.  This relaxed check is safe
            because ``probe_model_multimodal`` only reaches the video
            probe after the image probe has already passed, which
            filters out text-only models that silently accept media
            payloads (e.g. qwen3-max).
        """
        answer = (res.choices[0].message.content or "").lower().strip()
        # Primary check: answer contains a blue-family color keyword.
        # Models may describe the solid-blue video as "blue", "navy",
        # "azure", "cobalt", "cyan", "indigo", "蓝" etc.
        _BLUE_KW = ("blue", "navy", "azure", "cobalt", "cyan", "indigo", "蓝")
        if any(kw in answer for kw in _BLUE_KW):
            elapsed = time.monotonic() - start_time
            logger.info(
                "Video probe done: model=%s result=True %.2fs",
                model_id,
                elapsed,
            )
            return True, f"Video supported (answer={answer!r})"
        # Fallback: reasoning models may put analysis in reasoning_content.
        reasoning = ""
        msg = res.choices[0].message
        if hasattr(msg, "reasoning_content") and msg.reasoning_content:
            reasoning = msg.reasoning_content.lower()
        if reasoning and any(kw in reasoning for kw in _BLUE_KW):
            elapsed = time.monotonic() - start_time
            logger.info(
                "Video probe done: model=%s result=True %.2fs",
                model_id,
                elapsed,
            )
            return (
                True,
                f"Video supported (reasoning, answer={answer!r})",
            )
        # HTTP URL fallback: accept any non-empty response as evidence
        # of video support (see docstring for safety rationale).
        if is_http and answer:
            elapsed = time.monotonic() - start_time
            logger.info(
                "Video probe done: model=%s result=True (http) %.2fs",
                model_id,
                elapsed,
            )
            return True, f"Video supported (http, answer={answer!r})"
        elapsed = time.monotonic() - start_time
        logger.info(
            "Video probe done: model=%s result=False answer=%r %.2fs",
            model_id,
            answer,
            elapsed,
        )
        return (
            False,
            f"Model did not recognise video (answer={answer!r})",
        )


class _FreeSuffixProviderMixin:
    """Mixin for providers that mark models as free by suffix.

    Free models are detected live from the OpenAI-compatible
    ``GET /v1/models`` endpoint by a stable id suffix (e.g. ``-free``).
    There is no "free models only" API on the provider side, so the
    client filters by suffix. Results are cached for a configurable TTL
    so the Agent always uses the latest free list without hammering the
    endpoint on every call.
    """

    # Implemented as methods (not class attributes) so pydantic never tries
    # to treat them as model fields / PrivateAttrs and silently drop values.
    # Suffix tuples are supported natively by str.endswith(), which lets one
    # provider match several free-model conventions (see KiloProvider).
    def _free_suffix(self) -> tuple[str, ...]:
        return ("-free",)

    def _free_priority(self) -> tuple[str, ...]:
        return ()

    def _unavailable_model_ids(self) -> tuple[str, ...]:
        """Model ids the provider advertises but no longer serves (or that
        are unusable from this client). Filtered out of ``fetch_models`` so
        the UI / Agent never surface dead entries. Override per provider;
        mirrors upstream QwenPaw's ``_UNAVAILABLE_MODEL_IDS``.
        """
        return ()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._free_cache: List[ModelInfo] | None = None
        self._free_cache_ts: float = 0.0

    def model_post_init(self, __context) -> None:
        # Runs for BOTH ``__init__`` and pydantic ``model_validate`` (the path
        # provider_manager actually uses to rebuild providers from config), so
        # the static ``self.models`` catalog is always scrubbed of dead entries.
        # NOTE: do not touch ``self._free_cache`` here — this hook fires *during*
        # ``super().__init__`` validation, before the ``__init__`` cache init.
        # Mirror the ``fetch_models`` filter onto the static ``self.models``
        # catalog: a provider may advertise models it no longer serves (or
        # that are unusable from this client). Drop them here so the UI
        # provider picker and ``has_model`` never surface dead entries. Guarded
        # by the (usually empty) ``_unavailable_model_ids`` set, so non-OpenCode
        # free providers are unaffected.
        unavailable = set(self._unavailable_model_ids())
        if unavailable and self.models:
            self.models = [m for m in self.models if m.id not in unavailable]
        # Cooperate with any parent that also defines model_post_init.
        super_method = getattr(super(), "model_post_init", None)
        if super_method is not None:
            super_method(__context)

    # -- cache helpers -------------------------------------------------
    @staticmethod
    def _free_cache_ttl() -> float:
        """TTL for the cached free-model list, in seconds (env tunable)."""
        try:
            return float(os.environ.get("OPENCODE_FREE_CACHE_TTL", "3600"))
        except (TypeError, ValueError):
            return 3600.0

    def _free_cache_valid(self) -> bool:
        if self._free_cache is None:
            return False
        return (time.monotonic() - self._free_cache_ts) < self._free_cache_ttl()

    @staticmethod
    def _keep_only_free() -> bool:
        """Whether ``fetch_models`` should drop paid models entirely.

        Defaults to True: for free-only gateways (OpenCode, Kilo, ...) the
        paid models are unusable, so they are filtered out of the list the
        UI and Agent see. Set ``FREE_PROVIDER_KEEP_ALL=1`` to expose every
        model (e.g. when a real paid key is configured elsewhere).
        """
        return os.environ.get("FREE_PROVIDER_KEEP_ALL", "0") not in (
            "1",
            "true",
            "True",
        )

    async def fetch_models(
        self,
        timeout: float = 5,
        force_refresh: bool = False,
    ) -> List[ModelInfo]:
        """Fetch models and mark free ones by suffix.

        By default only free models are returned; paid models are dropped
        so the UI / Agent never surface unusable entries. Set
        ``FREE_PROVIDER_KEEP_ALL=1`` to keep everything.

        Args:
            timeout: Per-request timeout for the models endpoint.
            force_refresh: Bypass the in-memory cache (e.g. when a call
                returns ``model not found`` and we must re-pull live).
        """
        if not force_refresh and self._free_cache_valid():
            cached = list(self._free_cache)  # type: ignore[arg-type]
            if self._keep_only_free():
                cached = [m for m in cached if m.is_free]
            return cached

        try:
            client = self._client(timeout=timeout)
            payload = await client.models.list(timeout=timeout)
        except Exception:
            # On failure, fall back to a still-valid (stale) cache if we
            # have one, otherwise return empty so callers can use seeds.
            if self._free_cache is not None:
                return list(self._free_cache)
            return []

        suffixes = self._free_suffix()
        models: List[ModelInfo] = []
        seen: set[str] = set()
        for row in getattr(payload, "data", []) or []:
            model_id = str(
                getattr(row, "id", "") or "",
            ).strip()
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            is_free = model_id.endswith(suffixes)
            # cost==0 in the payload also means free (defensive rule).
            cost = getattr(row, "cost", None)
            if isinstance(cost, dict):
                try:
                    if float(cost.get("input", 1)) == 0 and float(
                        cost.get("output", 1)
                    ) == 0:
                        is_free = True
                except (TypeError, ValueError):
                    pass
            stripped_id = model_id
            for suffix in suffixes:
                if stripped_id.endswith(suffix):
                    stripped_id = stripped_id.removesuffix(suffix)
                    break
            display_name = (
                stripped_id
                .replace("-", " ")
                .replace("/", " - ")
                .title()
            )
            models.append(
                ModelInfo(
                    id=model_id,
                    name=display_name,
                    is_free=is_free,
                ),
            )

        unavailable = set(self._unavailable_model_ids())
        if unavailable:
            models = [m for m in models if m.id not in unavailable]

        self._free_cache = models
        self._free_cache_ts = time.monotonic()
        if self._keep_only_free():
            models = [m for m in models if m.is_free]
        return models

    def _store_free_cache(self, models: List[ModelInfo]) -> None:
        """Persist a normalized model list into the free-fallback cache.

        Providers that implement their own ``fetch_models`` (e.g. OpenRouter,
        which detects free models via pricing) can call this so the shared
        ``free_fallback_chain`` / cache logic stays usable.
        """
        self._free_cache = list(models)
        self._free_cache_ts = time.monotonic()

    def free_fallback_chain(self) -> List[str]:
        """Return free model ids ordered by preference for fallback use.

        When a free model is rate-limited (429) / rotated / times out,
        the Agent should try the next free model instead of failing. The
        chain respects ``_FREE_PRIORITY`` (substring match, first listed
        wins) and otherwise keeps the live discovery order.
        """
        models = self._free_cache or []
        free_ids = [m.id for m in models if m.is_free]
        if not self._free_priority():
            return free_ids

        def _rank(mid: str) -> int:
            for idx, token in enumerate(self._free_priority()):
                if token in mid:
                    return idx
            return len(self._free_priority())

        return sorted(free_ids, key=_rank)


class OpenCodeProvider(_FreeSuffixProviderMixin, OpenAIProvider):
    """OpenCode provider with dynamic free model detection.

    Free models are pulled live from ``https://opencode.ai/zen/v1/models``
    (OpenAI-compatible). There is no dedicated "free-only" API, so we
    filter by the ``-free`` id suffix. The list auto-updates via the
    cached ``fetch_models`` + ``force_refresh`` path.
    """

    def _free_suffix(self) -> tuple[str, ...]:
        return ("-free",)

    def _free_priority(self) -> tuple[str, ...]:
        return ("mimo", "deepseek", "nemotron", "big-pickle")

    def _unavailable_model_ids(self) -> tuple[str, ...]:
        # OpenCode still lists these in /zen/v1/models but no longer serves
        # them (404/400). Keep them out of the discovered free list so the UI
        # and fallback chain never try a dead model. Mirrors upstream QwenPaw.
        return ("deepseek-v4-flash-free", "nemotron-3-super-free")


class KiloProvider(_FreeSuffixProviderMixin, OpenAIProvider):
    """Kilo Code provider (OpenAI-compatible gateway).

    Free models are published with a ``:free`` id suffix (e.g.
    ``nvidia/nemotron-3-ultra-550b-a55b:free``). The official free
    auto-routers (``kilo-auto/free``, ``openrouter/free``) use a
    ``/free`` suffix instead, so both conventions are matched.
    """

    def _free_suffix(self) -> tuple[str, ...]:
        # Kilo exposes free models with ``:free`` (per-model) or
        # ``/free`` (official auto-router) id suffixes.
        return (":free", "/free")

    def _free_priority(self) -> tuple[str, ...]:
        return ("nemotron", "deepseek", "llama", "qwen")
