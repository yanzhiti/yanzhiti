"""Route outcome attribution for experience_router.

This module aligns a single routing decision, candidate snapshots and the
execution outcome to distinguish channel failure, context overload and task
input mismatch.  It is deterministic and performs no I/O.
"""

from typing import Any, Dict, List, Optional

NAME = "experience_route_outcome_attributor"
CAPABILITY = "为 experience_router 将单次路由决策、候选通道快照与实际执行结果对齐归因，区分通道本身失效、上下文压力超载与任务输入不适配，输出可解释的通道信用更新权重与下次重试约束。"
CONSUMER = "dual_model_gateway/experience_router.py"

_DEFAULT_MAX_PRESSURE = 0.7
_HIGH_PRESSURE = 0.7

_INPUT_ERROR_TOKENS = (
    "invalid_input",
    "invalid_argument",
    "bad_request",
    "schema",
    "validation",
    "contract",
    "missing_field",
    "missing_required",
    "type_error",
    "value_error",
    "unsupported_task",
    "unsupported_input",
    "malformed",
    "payload",
    "parse_error",
    "json_decode",
    "task_not_found",
    "not_executable",
)

_OVERLOAD_ERROR_TOKENS = (
    "timeout",
    "timed_out",
    "context_length",
    "context_window",
    "context_overflow",
    "token_limit",
    "max_tokens",
    "too_many_tokens",
    "kv_cache",
    "cache_pressure",
    "out_of_memory",
    "oom",
    "resource_exhausted",
    "rate_limit",
    "overloaded",
    "overload",
    "capacity",
    "queue_full",
)

_CHANNEL_ERROR_TOKENS = (
    "channel_down",
    "channel_unhealthy",
    "unhealthy",
    "unavailable",
    "connection",
    "connect_error",
    "network",
    "transport",
    "broken_pipe",
    "reset_by_peer",
    "auth",
    "unauthorized",
    "forbidden",
    "permission",
    "model_not_found",
    "endpoint",
    "provider_error",
    "internal_error",
    "server_error",
    "bad_gateway",
    "service_unavailable",
    "gateway_timeout",
    "crash",
    "exception",
)


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        try:
            result = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        # NaN and infinities are not meaningful pressure values.
        if result != result or result in (float("inf"), float("-inf")):
            return default
        return result
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            result = float(text)
        except (TypeError, ValueError):
            return default
        if result != result or result in (float("inf"), float("-inf")):
            return default
        return result
    return default


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    if value < low:
        return low
    if value > high:
        return high
    return value


def _round(value: float, digits: int = 6) -> float:
    rounded = round(float(value), digits)
    # Avoid returning negative zero.
    return 0.0 if rounded == 0 else rounded


def _norm_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip().lower()
    return str(value).strip().lower()


def _contains_any(text: str, tokens: tuple) -> bool:
    for token in tokens:
        if token in text:
            return True
    return False


def _candidate_for(channel: Any, candidates: Optional[List[dict]]) -> Dict[str, Any]:
    if not isinstance(candidates, list):
        return {}
    for item in candidates:
        if isinstance(item, dict) and item.get("channel") == channel:
            return item
    return {}


def _is_unhealthy(candidate: Dict[str, Any], outcome: Dict[str, Any]) -> bool:
    if candidate.get("healthy") is False:
        return True
    if candidate.get("available") is False:
        return True
    if candidate.get("enabled") is False:
        return True
    status = _norm_text(candidate.get("status"))
    if status in ("down", "unhealthy", "offline", "disabled", "unavailable", "broken"):
        return True
    health = _as_float(candidate.get("health"))
    if health is not None and health <= 0.0:
        return True
    # Explicit outcome-side channel health flags are strong evidence.
    if outcome.get("channel_healthy") is False:
        return True
    if outcome.get("channel_available") is False:
        return True
    return False


def _extract_pressure(decision: Dict[str, Any], outcome: Dict[str, Any], candidate: Dict[str, Any]) -> Optional[float]:
    for source in (outcome, decision, candidate):
        for key in ("context_pressure", "pressure", "context_load"):
            if key in source:
                value = _as_float(source.get(key))
                if value is not None:
                    return _clamp(value)
    context = outcome.get("context")
    if isinstance(context, dict):
        for key in ("pressure", "context_pressure", "usage_ratio"):
            value = _as_float(context.get(key))
            if value is not None:
                return _clamp(value)
    tokens = _as_float(outcome.get("context_tokens"), None)
    limit = _as_float(outcome.get("context_limit"), None)
    if tokens is not None and limit is not None and limit > 0:
        return _clamp(tokens / limit)
    return None


def _extract_max_pressure(decision: Dict[str, Any], candidate: Dict[str, Any]) -> float:
    for source in (decision, candidate):
        for key in ("max_context_pressure", "retry_max_context_pressure", "pressure_threshold"):
            value = _as_float(source.get(key))
            if value is not None:
                return _round(_clamp(value))
    return _DEFAULT_MAX_PRESSURE


def _status_is_success(status: str, outcome: Dict[str, Any]) -> bool:
    if status in ("ok", "success", "succeeded", "completed", "complete"):
        return True
    if outcome.get("ok") is True and status not in ("error", "failed", "failure"):
        return True
    return False


def _status_is_failure(status: str, outcome: Dict[str, Any]) -> bool:
    if status in ("error", "failed", "failure", "timeout", "rejected", "exception"):
        return True
    if outcome.get("ok") is False:
        return True
    if outcome.get("error") not in (None, ""):
        return True
    return False


def _looks_like_input_mismatch(decision: Dict[str, Any], outcome: Dict[str, Any], error_text: str) -> bool:
    if _contains_any(error_text, _INPUT_ERROR_TOKENS):
        return True
    if outcome.get("input_valid") is False:
        return True
    if outcome.get("contract_valid") is False:
        return True
    if outcome.get("schema_valid") is False:
        return True
    code = _as_float(outcome.get("status_code"), None)
    if code is not None and int(code) in (400, 404, 405, 409, 413, 415, 422):
        # 413/422 are payload/contract problems rather than channel health.
        return True
    reason = _norm_text(outcome.get("reason") or outcome.get("failure_reason"))
    if _contains_any(reason, _INPUT_ERROR_TOKENS):
        return True
    task = decision.get("task")
    if isinstance(task, dict) and task.get("valid") is False:
        return True
    return False


def _looks_like_overload(pressure: Optional[float], error_text: str, outcome: Dict[str, Any]) -> bool:
    if pressure is not None and pressure >= _HIGH_PRESSURE:
        return True
    if outcome.get("context_overflow") is True or outcome.get("overloaded") is True:
        return True
    if _contains_any(error_text, _OVERLOAD_ERROR_TOKENS):
        # Timeout alone is ambiguous, but explicit context/KV/token pressure
        # signals make overload the primary attribution.
        if any(tok in error_text for tok in ("context", "token", "kv", "memory", "oom", "overload", "capacity", "rate_limit", "queue")):
            return True
        if pressure is not None and pressure >= 0.5:
            return True
    reason = _norm_text(outcome.get("reason") or outcome.get("failure_reason"))
    if _contains_any(reason, _OVERLOAD_ERROR_TOKENS) and pressure is not None and pressure >= 0.5:
        return True
    return False


def _looks_like_channel_failure(error_text: str, outcome: Dict[str, Any], unhealthy: bool) -> bool:
    if unhealthy:
        return True
    if outcome.get("channel_fault") is True or outcome.get("provider_fault") is True:
        return True
    if _contains_any(error_text, _CHANNEL_ERROR_TOKENS):
        return True
    code = _as_float(outcome.get("status_code"), None)
    if code is not None and int(code) in (401, 403, 500, 502, 503, 504):
        return True
    # A bare timeout with no pressure evidence and a healthy candidate is
    # weak evidence; treat repeated explicit channel errors as channel fault.
    if error_text in ("timeout", "timed_out") and outcome.get("channel_timeout") is True:
        return True
    return False


def run(decision: dict, outcome: dict, candidates: list[dict] | None = None) -> dict:
    """Attribute one route outcome and return credit/retry guidance.

    The returned mapping intentionally contains only the stable contract
    fields: ``category``, ``credit_delta`` and ``retry``.
    """
    dec = _as_dict(decision)
    out = _as_dict(outcome)

    channel = dec.get("channel")
    if channel is None:
        channel = out.get("channel")
    if channel is None:
        channel = ""

    candidate = _candidate_for(channel, candidates)
    status = _norm_text(out.get("status"))
    error_text = _norm_text(out.get("error"))
    if not error_text:
        error_text = _norm_text(out.get("error_type") or out.get("code"))

    pressure = _extract_pressure(dec, out, candidate)
    max_pressure = _extract_max_pressure(dec, candidate)
    unhealthy = _is_unhealthy(candidate, out)

    if _status_is_success(status, out):
        category = "channel_success"
        credit_delta = 0.05
        allow_retry = False
    elif _status_is_failure(status, out):
        # Order matters: input contract failures must never be converted into
        # channel credit penalties, even when pressure is also elevated.
        if _looks_like_input_mismatch(dec, out, error_text):
            category = "input_mismatch"
            credit_delta = 0.0
            allow_retry = False
        elif _looks_like_overload(pressure, error_text, out):
            category = "context_overload"
            credit_delta = 0.0
            allow_retry = True
        elif _looks_like_channel_failure(error_text, out, unhealthy):
            category = "channel_failure"
            credit_delta = -0.2 if unhealthy else -0.15
            allow_retry = False
        else:
            # Unknown failure with healthy channel and non-high pressure:
            # avoid blaming the channel without evidence.
            category = "unknown_failure"
            credit_delta = 0.0
            allow_retry = False
    else:
        # Missing/ambiguous status: only attribute channel failure with direct
        # evidence, otherwise remain neutral.
        if unhealthy or _contains_any(error_text, _CHANNEL_ERROR_TOKENS):
            category = "channel_failure"
            credit_delta = -0.1
            allow_retry = False
        elif _looks_like_input_mismatch(dec, out, error_text):
            category = "input_mismatch"
            credit_delta = 0.0
            allow_retry = False
        elif _looks_like_overload(pressure, error_text, out):
            category = "context_overload"
            credit_delta = 0.0
            allow_retry = True
        else:
            category = "unknown"
            credit_delta = 0.0
            allow_retry = False

    # Retry pressure bound: for context overload, keep the same channel but
    # require a lower-pressure retry context.  For other categories the bound
    # is still reported deterministically for downstream policy consumers.
    if category == "context_overload":
        if pressure is not None and pressure > max_pressure:
            retry_pressure = max_pressure
        else:
            retry_pressure = max_pressure
    else:
        retry_pressure = max_pressure

    retry_pressure = _round(_clamp(retry_pressure), 6)
    credit_delta = _round(credit_delta, 6)

    return {
        "category": category,
        "credit_delta": credit_delta,
        "retry": {
            "allow": bool(allow_retry),
            "channel": channel,
            "max_context_pressure": retry_pressure,
        },
    }
