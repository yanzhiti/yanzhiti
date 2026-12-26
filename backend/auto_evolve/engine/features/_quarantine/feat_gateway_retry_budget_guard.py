"""Deterministic retry budget guard for the dual-model gateway."""

NAME = "gateway_retry_budget_guard"
CAPABILITY = "为双模型网关按请求紧迫度、候选模型近期失败与剩余重试预算生成确定性的重试、切换模型或快速失败决策，避免在预算耗尽后仍对同源故障重复调用。"
CONSUMER = "dual_model_gateway/gateway.py 中的请求重试与模型降级循环（在每次调用失败准备重试前调用 run 决定 retry/switch/fail）"

_TRANSIENT = {"timeout", "rate_limit", "overloaded", "network", "connection", "unavailable", "transient", "5xx", "429", "503"}
_NON_RETRYABLE = {"invalid_request", "auth", "authentication", "permission", "forbidden", "not_found", "bad_request", "schema", "context_length", "401", "403", "400", "404"}


def _num(value, default=0):
    try:
        if isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _kind(entry):
    if not isinstance(entry, dict):
        return "unknown"
    raw = entry.get("error_type", entry.get("error", entry.get("reason", entry.get("status", "unknown"))))
    text = str(raw).strip().lower()
    for token in _NON_RETRYABLE:
        if token in text:
            return "non_retryable"
    for token in _TRANSIENT:
        if token in text:
            return "transient"
    if entry.get("retryable") is True:
        return "transient"
    if entry.get("retryable") is False:
        return "non_retryable"
    return "unknown"


def _model(entry):
    if isinstance(entry, dict):
        return entry.get("model") or entry.get("model_id") or entry.get("channel")
    return None


def _same_origin(a, b):
    if a == "unknown" or b == "unknown":
        return a == b
    return a == b


def run(request_context: dict, attempt_history: list, budget: dict) -> dict:
    ctx = request_context if isinstance(request_context, dict) else {}
    hist = list(attempt_history) if isinstance(attempt_history, list) else []
    bud = budget if isinstance(budget, dict) else {}
    max_retries = max(0, int(_num(bud.get("max_retries", bud.get("limit", 0)), 0)))
    remaining = bud.get("remaining", bud.get("remaining_retries", bud.get("retry_budget")))
    remaining = max(0, int(_num(remaining, max(0, max_retries - len(hist))))) if remaining is not None else max(0, max_retries - len(hist))
    max_same = max(1, int(_num(bud.get("max_same_origin", bud.get("max_consecutive_same_error", 2)), 2)))
    current = ctx.get("model") or ctx.get("current_model") or (_model(hist[-1]) if hist else None)
    candidates = ctx.get("candidates") or ctx.get("candidate_models") or bud.get("candidates") or []
    if isinstance(candidates, str):
        candidates = [candidates]
    ordered = []
    for item in list(candidates) + ([current] if current is not None else []):
        name = item.get("model") if isinstance(item, dict) else item
        if name is not None and name not in ordered:
            ordered.append(name)
    last = hist[-1] if hist and isinstance(hist[-1], dict) else {}
    last_kind = _kind(last)
    last_model = _model(last) or current
    streak = 0
    for entry in reversed(hist):
        if _model(entry) == last_model and _same_origin(_kind(entry), last_kind):
            streak += 1
        else:
            break
    urgency = str(ctx.get("urgency", ctx.get("priority", "normal"))).lower()
    urgent = urgency in {"high", "urgent", "critical", "p0", "p1"}
    recent_failures = {}
    for entry in hist:
        m = _model(entry)
        if m is not None:
            recent_failures[m] = recent_failures.get(m, 0) + 1
    alternatives = []
    for name in ordered:
        if name == current or name == last_model:
            continue
        m_entries = [e for e in hist if _model(e) == name]
        m_streak = 0
        for e in reversed(m_entries):
            if _kind(e) == last_kind and last_kind != "unknown":
                m_streak += 1
            else:
                break
        if m_streak < max_same and recent_failures.get(name, 0) < max_same + 1:
            alternatives.append(name)
    reasons = []
    action = "retry"
    target = current
    if remaining <= 0:
        action, target = "fail", None
        reasons.append("retry_budget_exhausted")
    elif last_kind == "non_retryable":
        if alternatives and not urgent:
            action, target = "switch", alternatives[0]
            reasons.append("non_retryable_on_current_switch_candidate")
        elif alternatives and last_kind == "non_retryable" and str(last.get("scope", "")).lower() == "model":
            action, target = "switch", alternatives[0]
            reasons.append("model_scoped_non_retryable")
        else:
            action, target = "fail", None
            reasons.append("non_retryable_error")
    elif streak >= max_same and last_model is not None:
        if alternatives:
            action, target = "switch", alternatives[0]
            reasons.append("consecutive_same_origin_failure_limit")
        else:
            action, target = "fail", None
            reasons.append("same_origin_failure_limit_no_candidate")
    elif not alternatives and last_kind == "unknown" and streak >= max_same:
        action, target = "fail", None
        reasons.append("unknown_failure_repeated")
    else:
        reasons.append("transient_failure_budget_available" if last_kind == "transient" else "budget_available")
        if alternatives and (urgent or recent_failures.get(current, 0) >= 1):
            action, target = "switch", alternatives[0]
            reasons.append("prefer_clean_candidate")
    allowed = min(remaining, 1) if action in {"retry", "switch"} else 0
    return {
        "action": action,
        "decision": action,
        "model": target,
        "target_model": target,
        "retry_model": target if action == "retry" else None,
        "allowed_attempts": allowed,
        "remaining_budget": remaining,
        "budget_after": max(0, remaining - allowed),
        "same_origin_streak": streak,
        "error_class": last_kind,
        "reasons": reasons,
        "candidates": alternatives,
    }
