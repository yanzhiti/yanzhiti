# -*- coding: utf-8 -*-
"""Deterministic fallback/model-selection planning for the dual-model gateway.

Pure function used by ``dual_model_gateway/gateway.py`` before dispatching a
request: filters out failed/open-circuit models, orders fallbacks by route
signals, and refuses cache reuse when compressed context is incomplete.
"""

NAME = "gateway_fallback_decision_planner"
CAPABILITY = (
    "基于双模型网关的候选响应、体验路由信号与压缩缓存状态，为每次请求生成"
    "可解释的模型选择、降级重试或缓存复用决策，避免无依据切换与重复失败调用"
)
CONSUMER = (
    "dual_model_gateway/gateway.py DualModelGateway.chat_completion 在分发请求前调用 "
    "feature_registry.call(\"gateway_fallback_decision_planner\", ...) 获取首选/回退/缓存决策"
)

_DEFAULT_FAIL_LIMIT = 2


def _failed_models(failure_history, limit):
    failed = {}
    for item in failure_history or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("model") or item.get("name") or "")
        if not name:
            continue
        count = item.get("consecutive_failures", item.get("failures", 0))
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 0
        open_ = bool(item.get("circuit_open") or item.get("disabled"))
        if open_ or count >= limit:
            failed[name] = "circuit_open" if open_ else f"consecutive_failures={count}"
    return failed


def run(request_context: dict, candidate_models: list, route_signals: dict,
        cache_state: dict, failure_history: list) -> dict:
    ctx = request_context if isinstance(request_context, dict) else {}
    signals = route_signals if isinstance(route_signals, dict) else {}
    cache = cache_state if isinstance(cache_state, dict) else {}
    limit = int(signals.get("failure_limit", _DEFAULT_FAIL_LIMIT) or _DEFAULT_FAIL_LIMIT)
    failed = _failed_models(failure_history, limit)

    candidates = []
    for model in candidate_models or []:
        name = str(model)
        if name and name not in candidates:
            candidates.append(name)
    usable = [m for m in candidates if m not in failed]
    if not usable:
        return {"preferred": None, "fallbacks": [], "reuse_cache": False,
                "reasons": ["no_usable_model"],
                "excluded": {k: v for k, v in sorted(failed.items())}}

    def score(model):
        raw = signals.get(model, signals.get("default", 0.0))
        try:
            return float(raw)
        except (TypeError, ValueError):
            return 0.0

    ordered = sorted(usable, key=lambda m: (-score(m), m))
    compressed = bool(cache.get("compressed"))
    complete = cache.get("context_complete", cache.get("complete", True))
    reusable = bool(cache.get("reusable", False))
    reuse = reusable and (not compressed or bool(complete))
    reasons = []
    if failed:
        reasons.append(f"excluded_failed={sorted(failed)}")
    if compressed and not complete:
        reasons.append("compressed_context_incomplete:cache_reuse_denied")
    elif reuse:
        reasons.append("cache_reusable")
    return {
        "preferred": ordered[0],
        "fallbacks": ordered[1:],
        "reuse_cache": reuse,
        "reasons": reasons,
        "excluded": {k: v for k, v in sorted(failed.items())},
        "request_tag": str(ctx.get("id") or ctx.get("request_id") or ""),
    }
