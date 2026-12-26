# -*- coding: utf-8 -*-
# pylint: disable=protected-access
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import jsonschema
import pytest
from jsonschema.exceptions import ValidationError

from yanzhiti.providers.retry_chat_model import (
    RETRYABLE_STATUS_CODES,
    RetryConfig,
    RateLimitConfig,
    RetryChatModel,
    _coerce_structured_output,
    _compute_backoff,
    _extract_retry_after,
    _inject_reasoning_content,
    _is_missing_reasoning_content_error,
    _is_rate_limit,
    _is_retryable,
    _normalize_rate_limit_config,
    _normalize_retry_config,
)

# ---------------------------------------------------------------------------
# _is_retryable
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("code", sorted(RETRYABLE_STATUS_CODES))
def test_is_retryable_status_codes(code: int) -> None:
    exc = Exception()
    exc.status_code = code  # type: ignore[attr-defined]
    assert _is_retryable(exc) is True


def test_is_retryable_non_retryable_code() -> None:
    exc = Exception()
    exc.status_code = 400  # type: ignore[attr-defined]
    assert _is_retryable(exc) is False


def test_is_retryable_no_status_code() -> None:
    assert _is_retryable(Exception("plain")) is False


# ---------------------------------------------------------------------------
# _is_rate_limit
# ---------------------------------------------------------------------------


def test_is_rate_limit_429() -> None:
    exc = Exception()
    exc.status_code = 429  # type: ignore[attr-defined]
    assert _is_rate_limit(exc) is True


def test_is_rate_limit_500() -> None:
    exc = Exception()
    exc.status_code = 500  # type: ignore[attr-defined]
    assert _is_rate_limit(exc) is False


def test_is_rate_limit_no_attr() -> None:
    assert _is_rate_limit(Exception()) is False


# ---------------------------------------------------------------------------
# _is_missing_reasoning_content_error
# ---------------------------------------------------------------------------


def test_missing_reasoning_content_400() -> None:
    exc = Exception("reasoning_content is required")
    exc.status_code = 400  # type: ignore[attr-defined]
    assert _is_missing_reasoning_content_error(exc) is True


def test_missing_reasoning_content_wrong_status() -> None:
    exc = Exception("reasoning_content is required")
    exc.status_code = 500  # type: ignore[attr-defined]
    assert _is_missing_reasoning_content_error(exc) is False


def test_missing_reasoning_content_wrong_message() -> None:
    exc = Exception("some other error")
    exc.status_code = 400  # type: ignore[attr-defined]
    assert _is_missing_reasoning_content_error(exc) is False


# ---------------------------------------------------------------------------
# _inject_reasoning_content
# ---------------------------------------------------------------------------


def test_inject_reasoning_content_via_kwargs() -> None:
    messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
        {"role": "user", "content": "bye"},
    ]
    result = _inject_reasoning_content((), {"messages": messages})
    assert result is True
    assert messages[1]["reasoning_content"] == " "
    assert "reasoning_content" not in messages[0]
    assert "reasoning_content" not in messages[2]


def test_inject_reasoning_content_via_args() -> None:
    messages = [{"role": "assistant", "content": "x"}]
    result = _inject_reasoning_content((messages,), {})
    assert result is True
    assert messages[0]["reasoning_content"] == " "


def test_inject_reasoning_content_already_present() -> None:
    messages = [
        {"role": "assistant", "content": "x", "reasoning_content": "think"},
    ]
    result = _inject_reasoning_content((), {"messages": messages})
    assert result is False
    assert messages[0]["reasoning_content"] == "think"


def test_inject_reasoning_content_no_messages() -> None:
    assert _inject_reasoning_content((), {}) is False


def test_inject_reasoning_content_empty_list() -> None:
    assert _inject_reasoning_content((), {"messages": []}) is False


# ---------------------------------------------------------------------------
# _extract_retry_after
# ---------------------------------------------------------------------------


def test_extract_retry_after_from_headers() -> None:
    exc = Exception()
    exc.headers = {"Retry-After": "5.0"}  # type: ignore[attr-defined]
    assert _extract_retry_after(exc) == 5.0


def test_extract_retry_after_lowercase() -> None:
    exc = Exception()
    exc.headers = {"retry-after": "3"}  # type: ignore[attr-defined]
    assert _extract_retry_after(exc) == 3.0


def test_extract_retry_after_from_response() -> None:
    exc = Exception()
    exc.response = SimpleNamespace(  # type: ignore[attr-defined]
        headers={"Retry-After": "10"},
    )
    assert _extract_retry_after(exc) == 10.0


def test_extract_retry_after_no_header() -> None:
    exc = Exception()
    exc.headers = {}  # type: ignore[attr-defined]
    assert _extract_retry_after(exc) is None


def test_extract_retry_after_no_attrs() -> None:
    assert _extract_retry_after(Exception()) is None


def test_extract_retry_after_non_numeric() -> None:
    exc = Exception()
    exc.headers = {"Retry-After": "not-a-number"}  # type: ignore[attr-defined]
    assert _extract_retry_after(exc) is None


# ---------------------------------------------------------------------------
# _compute_backoff
# ---------------------------------------------------------------------------


def test_compute_backoff_first_attempt() -> None:
    cfg = RetryConfig(backoff_base=2.0, backoff_cap=60.0)
    assert _compute_backoff(1, cfg) == 2.0


def test_compute_backoff_second_attempt() -> None:
    cfg = RetryConfig(backoff_base=2.0, backoff_cap=60.0)
    assert _compute_backoff(2, cfg) == 4.0


def test_compute_backoff_third_attempt() -> None:
    cfg = RetryConfig(backoff_base=2.0, backoff_cap=60.0)
    assert _compute_backoff(3, cfg) == 8.0


def test_compute_backoff_capped() -> None:
    cfg = RetryConfig(backoff_base=2.0, backoff_cap=5.0)
    assert _compute_backoff(10, cfg) == 5.0


def test_compute_backoff_zero_attempt() -> None:
    cfg = RetryConfig(backoff_base=3.0, backoff_cap=60.0)
    assert _compute_backoff(0, cfg) == 3.0


# ---------------------------------------------------------------------------
# _normalize_retry_config
# ---------------------------------------------------------------------------


def test_normalize_retry_config_none_returns_default() -> None:
    result = _normalize_retry_config(None)
    assert isinstance(result, RetryConfig)


def test_normalize_retry_config_clamps_backoff_base() -> None:
    cfg = RetryConfig(backoff_base=0.01, backoff_cap=60.0)
    result = _normalize_retry_config(cfg)
    assert result.backoff_base == 0.1


def test_normalize_retry_config_cap_at_least_base() -> None:
    cfg = RetryConfig(backoff_base=10.0, backoff_cap=1.0)
    result = _normalize_retry_config(cfg)
    assert result.backoff_cap >= result.backoff_base


def test_normalize_retry_config_min_retries() -> None:
    cfg = RetryConfig(max_retries=0)
    result = _normalize_retry_config(cfg)
    assert result.max_retries >= 1


# ---------------------------------------------------------------------------
# _normalize_rate_limit_config
# ---------------------------------------------------------------------------


def test_normalize_rate_limit_config_none_returns_default() -> None:
    result = _normalize_rate_limit_config(None)
    assert isinstance(result, RateLimitConfig)


def test_normalize_rate_limit_config_clamps() -> None:
    cfg = RateLimitConfig(
        max_concurrent=0,
        max_qpm=-1,
        pause_seconds=0.1,
        jitter_range=-1.0,
        acquire_timeout=1.0,
    )
    result = _normalize_rate_limit_config(cfg)
    assert result.max_concurrent >= 1
    assert result.max_qpm >= 0
    assert result.pause_seconds >= 1.0
    assert result.jitter_range >= 0.0
    assert result.acquire_timeout >= 10.0


# ===========================================================================
# _coerce_structured_output
#
# Behavioural spec:
#   When the LLM returns a structured output that violates the schema's
#   ``maxLength`` constraint on a string field, ``_coerce_structured_output``
#   walks the instance alongside the schema and truncates the offending
#   strings so the result can be re-validated.
#
#   - Returns ``(coerced_instance, applied_descriptions)``.
#   - Never mutates the original instance (deep copy).
#   - Only ``type: string`` fields with a declared ``maxLength`` are touched.
#   - Recurses into nested objects and arrays.
#   - When nothing needs fixing, returns an instance equal to the input.
# ===========================================================================


def test_coerce_truncates_top_level_string_to_maxlength() -> None:
    schema = {
        "type": "object",
        "properties": {"task_overview": {"type": "string", "maxLength": 10}},
    }
    instance = {"task_overview": "a" * 25}
    coerced, applied = _coerce_structured_output(instance, schema)
    assert coerced["task_overview"] == "a" * 10
    assert len(applied) == 1
    assert "task_overview" in applied[0]


def test_coerce_truncates_nested_object_string() -> None:
    schema = {
        "type": "object",
        "properties": {
            "meta": {
                "type": "object",
                "properties": {"title": {"type": "string", "maxLength": 5}},
            },
        },
    }
    instance = {"meta": {"title": "abcdefghij"}}
    coerced, applied = _coerce_structured_output(instance, schema)
    assert coerced["meta"]["title"] == "abcde"
    assert len(applied) == 1


def test_coerce_truncates_strings_inside_array_items() -> None:
    schema = {
        "type": "object",
        "properties": {
            "tags": {
                "type": "array",
                "items": {"type": "string", "maxLength": 3},
            },
        },
    }
    instance = {"tags": ["xxxxx", "yy", "zzzzzz"]}
    coerced, applied = _coerce_structured_output(instance, schema)
    assert coerced["tags"] == ["xxx", "yy", "zzz"]
    assert len(applied) == 2


def test_coerce_fixes_multiple_fields_at_once() -> None:
    schema = {
        "type": "object",
        "properties": {
            "a": {"type": "string", "maxLength": 2},
            "b": {"type": "string", "maxLength": 3},
        },
    }
    instance = {"a": "aaaa", "b": "bbbb"}
    coerced, applied = _coerce_structured_output(instance, schema)
    assert coerced == {"a": "aa", "b": "bbb"}
    assert len(applied) == 2


def test_coerce_does_not_modify_original_instance() -> None:
    schema = {
        "type": "object",
        "properties": {"x": {"type": "string", "maxLength": 3}},
    }
    instance = {"x": "abcdef", "nested": {"y": "zzzzzz"}}
    original_x = instance["x"]
    _coerce_structured_output(instance, schema)
    # caller's instance is untouched
    assert instance["x"] == original_x


def test_coerce_returns_equivalent_instance_when_nothing_to_fix() -> None:
    schema = {
        "type": "object",
        "properties": {"ok": {"type": "string", "maxLength": 10}},
    }
    instance = {"ok": "fine"}
    coerced, applied = _coerce_structured_output(instance, schema)
    assert coerced == instance
    assert applied == []


def test_coerce_passes_jsonschema_validate_after_truncation() -> None:
    """End-to-end: a schema-violating LLM output must validate after coercion."""
    schema = {
        "type": "object",
        "properties": {
            "task_overview": {
                "type": "string",
                "maxLength": 300,
                "title": "Task Overview",
            },
        },
        "required": ["task_overview"],
    }
    too_long = (
        "Fix KiCad 10 format compatibility across the EDA105 PCB pipeline to "
        "reduce unconnected items (unco) and DRC violations. The core issue: "
        "KiCad 10 changed net format from `(net N \"NAME\")` to `(net \"NAME\")`, "
        "breaking regex-based parsing in multiple files. User wants top-down "
        "thinking, fully autonomous execution, no choices — just do it."
        "北极星: AI原生EDA世界第一."
    )
    assert len(too_long) > 300
    instance = {"task_overview": too_long}
    # Original instance must fail validation
    with pytest.raises(ValidationError):
        jsonschema.validate(instance, schema)
    coerced, applied = _coerce_structured_output(instance, schema)
    assert len(applied) == 1
    assert len(coerced["task_overview"]) == 300
    # Coerced instance must now pass validation
    jsonschema.validate(coerced, schema)


# ===========================================================================
# RetryChatModel.generate_structured_output
#
# Behavioural spec:
#   - When the inner model raises ``jsonschema.ValidationError`` and the
#     violation can be fixed by truncation, the coerced instance is returned
#     (wrapped in a StructuredResponse) instead of propagating the error.
#     This prevents the SSE stream from being torn down by a transient LLM
#     over-generation — the root cause of the "Answers have stopped"
#     symptom reported in production.
#   - When the violation cannot be fixed by truncation, the *original*
#     ValidationError is re-raised.
#   - Non-ValidationError exceptions propagate unchanged.
#   - Successful inner calls return the result directly (no coercion).
#
# To exercise the traceback-based recovery path the fake inner model
# delegates to a function named ``_call_api_with_structured_output`` whose
# locals mirror agentscope's real implementation; this lets the extractor
# find the top-level structured_output exactly as it would in production.
# ===========================================================================


async def _call_api_with_structured_output(structured_output, structured_model):
    """Mimic agentscope's validation step.

    The function name and local variable names intentionally match
    agentscope's ``_call_api_with_structured_output`` so the
    traceback-based extractor in ``RetryChatModel`` can locate them.
    """
    input_schema = structured_model
    completed_response = SimpleNamespace(
        id="test-id",
        created_at="2026-06-27T00:00:00",
        usage=None,
    )
    # agentscope validates the dict-form schema with jsonschema.validate
    jsonschema.validate(structured_output, input_schema)

    from yanzhiticore.model._model_response import StructuredResponse

    return StructuredResponse(
        content=structured_output,
        id=completed_response.id,
        created_at=completed_response.created_at,
        usage=completed_response.usage,
    )


def _build_inner_with_side_effect(side_effect) -> MagicMock:
    inner = MagicMock()
    if callable(side_effect) and not isinstance(side_effect, Exception):
        # side_effect is an async function — assign directly
        inner.generate_structured_output = side_effect
    else:
        inner.generate_structured_output = AsyncMock(side_effect=side_effect)
    inner.credential = None
    inner.model = "mock-model"
    inner.parameters = None
    inner.stream = True
    inner.context_size = 32768
    return inner


def _make_retry_model(inner: MagicMock) -> RetryChatModel:
    """Build a RetryChatModel around a mock inner ChatModelBase."""
    return RetryChatModel(inner=inner)


def test_generate_structured_output_returns_coerced_on_maxlength_violation() -> (
    None
):
    schema = {
        "type": "object",
        "properties": {"task_overview": {"type": "string", "maxLength": 10}},
        "required": ["task_overview"],
    }
    bad_output = {"task_overview": "a" * 25}

    async def fake_inner(messages, structured_model):
        return await _call_api_with_structured_output(bad_output, structured_model)

    inner = _build_inner_with_side_effect(fake_inner)
    model = _make_retry_model(inner)

    import asyncio

    result = asyncio.run(
        model.generate_structured_output(messages=[], structured_model=schema),
    )
    assert result.content == {"task_overview": "a" * 10}


def test_generate_structured_output_reraises_when_coercion_insufficient() -> None:
    # Violation is a missing required field — truncation cannot fix it.
    schema = {
        "type": "object",
        "properties": {"x": {"type": "string", "maxLength": 5}},
        "required": ["x", "y"],
    }
    bad_output = {"x": "ok"}  # missing required "y"

    async def fake_inner(messages, structured_model):
        return await _call_api_with_structured_output(bad_output, structured_model)

    inner = _build_inner_with_side_effect(fake_inner)
    model = _make_retry_model(inner)

    import asyncio

    with pytest.raises(ValidationError):
        asyncio.run(
            model.generate_structured_output(messages=[], structured_model=schema),
        )


def test_generate_structured_output_reraises_when_context_unavailable() -> None:
    """When the ValidationError did not come from agentscope's frame
    (e.g. raised directly by a test mock), the original error must
    propagate unchanged — never silently swallowed."""
    schema = {
        "type": "object",
        "properties": {"x": {"type": "string", "maxLength": 5}},
        "required": ["x"],
    }
    bad_instance = {"x": "too long value"}
    try:
        jsonschema.validate(bad_instance, schema)
        raise AssertionError("expected ValidationError")
    except ValidationError as exc:
        # This error has no agentscope frame in its traceback, so the
        # extractor cannot recover the top-level structured_output.
        validation_error = exc

    inner = _build_inner_with_side_effect(validation_error)
    model = _make_retry_model(inner)

    import asyncio

    with pytest.raises(ValidationError):
        asyncio.run(model.generate_structured_output())


def test_generate_structured_output_propagates_non_validation_errors() -> None:
    inner = _build_inner_with_side_effect(RuntimeError("upstream boom"))
    model = _make_retry_model(inner)

    import asyncio

    with pytest.raises(RuntimeError, match="upstream boom"):
        asyncio.run(model.generate_structured_output())


def test_generate_structured_output_returns_inner_result_on_success() -> None:
    from yanzhiticore.model._model_response import StructuredResponse

    ok_response = StructuredResponse(content={"ok": True})
    inner = _build_inner_with_side_effect(AsyncMock(return_value=ok_response))
    model = _make_retry_model(inner)

    import asyncio

    result = asyncio.run(model.generate_structured_output())
    assert result is ok_response


# ===========================================================================
# Regression: OpenAI-compatible override layer frames
#
# Behavioural spec:
#   agentscope's OpenAI-compatible model overrides
#   ``_call_api_with_structured_output`` and delegates to ``super()``.
#   When validation fails, the traceback therefore contains TWO frames
#   named ``_call_api_with_structured_output``:
#     1. the override layer (lacks ``structured_output``/``input_schema``
#        locals — they only live in the base-class frame it calls)
#     2. the base-class layer (has the locals the extractor needs)
#
#   The extractor MUST walk past the override-layer frame and recover the
#   base-class locals; otherwise every structured-output ValidationError
#   from an OpenAI-compatible model propagates uncaught and tears down the
#   SSE stream ("Answers have stopped").  This is the exact production
#   stack: DeepSeek/Qwen via DashScope go through the override layer.
# ===========================================================================


def test_generate_structured_output_recovers_through_override_frame() -> None:
    """Two same-named frames in the traceback — extractor must find the
    base-class layer's locals, not stop at the override layer."""
    schema = {
        "type": "object",
        "properties": {"task_overview": {"type": "string", "maxLength": 10}},
        "required": ["task_overview"],
    }
    bad_output = {"task_overview": "a" * 25}

    # Base-class layer — owns structured_output/input_schema locals.
    # co_name MUST be _call_api_with_structured_output to mimic yanzhiticore.
    async def _call_api_with_structured_output(structured_model):  # noqa: F811
        structured_output = bad_output
        input_schema = structured_model
        completed_response = SimpleNamespace(
            id="test-id",
            created_at="2026-06-28T00:00:00",
            usage=None,
        )
        jsonschema.validate(structured_output, input_schema)  # raises
        from yanzhiticore.model._model_response import StructuredResponse

        return StructuredResponse(content=structured_output)

    base_layer = _call_api_with_structured_output

    # Override layer — SAME co_name, but lacks structured_output/input_schema
    # locals (mirrors agentscope's _openai_chat/_model.py override).
    async def _call_api_with_structured_output(structured_model):  # noqa: F811
        return await base_layer(structured_model)

    async def fake_inner(messages, structured_model):
        return await _call_api_with_structured_output(structured_model)

    inner = _build_inner_with_side_effect(fake_inner)
    model = _make_retry_model(inner)

    import asyncio

    result = asyncio.run(
        model.generate_structured_output(messages=[], structured_model=schema),
    )
    assert result.content == {"task_overview": "a" * 10}


# ===========================================================================
# Free-model fallback chain
#
# Behavioural spec:
#   When a free model (id ending in "-free") is rate-limited (429) / errors
#   and the RetryChatModel was constructed with ``free_fallback_models``
#   (the sibling free chain from OpenCodeProvider.free_fallback_chain()),
#   it switches ``self._inner.model`` to the next free model and retries
#   immediately — WITHOUT consuming the retry budget / backoff.  When the
#   chain is exhausted, normal retry/backoff applies.
# ===========================================================================


def _rate_limit_429() -> Exception:
    exc = Exception("rate limited")
    exc.status_code = 429  # type: ignore[attr-defined]
    return exc


def _build_inner_for_call() -> AsyncMock:
    inner = AsyncMock()
    inner.model = "mimo-v2.5-free"
    inner.credential = None
    inner.parameters = None
    inner.stream = True
    inner.context_size = 32768
    return inner


async def test_free_fallback_switches_model_on_429() -> None:
    """429 on the primary free model → switch to the sibling free model and
    retry immediately, returning its result."""
    inner = _build_inner_for_call()
    inner.side_effect = [_rate_limit_429(), "ok-from-deepseek"]

    model = RetryChatModel(
        inner=inner,
        free_fallback_models=["deepseek-v4-flash-free"],
    )
    result = await model(messages=[])
    assert result == "ok-from-deepseek"
    # model id was switched to the fallback before the successful retry
    assert inner.model == "deepseek-v4-flash-free"
    assert inner.await_count == 2


async def test_free_fallback_raises_when_chain_exhausted() -> None:
    """When every free model in the chain 429s, the error propagates."""
    inner = _build_inner_for_call()
    inner.side_effect = [_rate_limit_429(), _rate_limit_429()]

    model = RetryChatModel(
        inner=inner,
        free_fallback_models=["deepseek-v4-flash-free"],
    )
    with pytest.raises(Exception):
        await model(messages=[])
    # both the primary and the single fallback were attempted
    assert inner.await_count >= 2


async def test_no_fallback_when_disabled() -> None:
    """Without free_fallback_models, a retryable (non-429) error is retried
    normally and the model id is NOT switched."""
    inner = _build_inner_for_call()
    err = Exception("transient 500")
    err.status_code = 500  # type: ignore[attr-defined]
    inner.side_effect = [err, "recovered"]

    model = RetryChatModel(inner=inner)  # no free_fallback_models
    result = await model(messages=[])
    assert result == "recovered"
    # model id must NOT have been changed (no sibling to switch to)
    assert inner.model == "mimo-v2.5-free"
