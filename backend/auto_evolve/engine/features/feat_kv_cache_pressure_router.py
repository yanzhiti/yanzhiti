# -*- coding: utf-8 -*-
"""Deterministic KV-cache pressure evaluation and route/compress decisions.

Used by ``dual_model_gateway/kv_cache_compressor.py`` to decide, per request,
whether KV cache can be allowed as-is, must be compressed, should be routed to
another limit, or must be rejected. Pure function: no I/O, no mutation.
"""

NAME = "kv_cache_pressure_router"
CAPABILITY = (
    "根据上下文长度、KV 缓存占用与模型负载信号评估缓存压缩和路由策略，"
    "输出可解释的压缩级别与路由决策"
)
CONSUMER = (
    "dual_model_gateway/kv_cache_compressor.py KVCacheCompressor.prune 在剪枝前调用 "
    "feature_registry.call(\"kv_cache_pressure_router\", ...) 做压力路由预判"
)

_DEFAULT_LIMIT = 8192


def _as_int(value, default=0):
    try:
        if isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _limit_for(model, model_limits):
    limits = model_limits if isinstance(model_limits, dict) else {}
    if model and model in limits:
        return _as_int(limits[model], _DEFAULT_LIMIT)
    if "default" in limits:
        return _as_int(limits["default"], _DEFAULT_LIMIT)
    return _DEFAULT_LIMIT


def _decide(req, budget):
    rid = str(req.get("id") or req.get("request_id") or "")
    ctx = _as_int(req.get("context_tokens", req.get("tokens")), -1)
    cache = _as_int(req.get("cache_tokens", req.get("kv_tokens")), 0)
    if ctx < 0 or cache < 0:
        return {"id": rid, "action": "reject", "level": "none",
                "reason": "invalid_request: token counts must be non-negative integers"}
    limit = _limit_for(req.get("model"), req.get("_limits"))
    if ctx > limit:
        return {"id": rid, "action": "reject", "level": "none",
                "reason": f"exceeds_model_limit: context {ctx} > limit {limit}"}
    total = ctx + cache
    if total > budget:
        ratio = (float(total) / float(budget)) if budget > 0 else 2.0
        level = "aggressive" if ratio >= 1.5 else "moderate"
        return {"id": rid, "action": "compress", "level": level,
                "reason": f"over_cache_budget: {total} > {budget} (ratio {ratio:.2f})"}
    return {"id": rid, "action": "allow", "level": "none",
            "reason": f"within_budget: {total} <= {budget}"}


def run(requests: list[dict], cache_budget_tokens: int, model_limits: dict) -> dict:
    budget = _as_int(cache_budget_tokens, 0)
    if budget < 0:
        budget = 0
    limits = model_limits if isinstance(model_limits, dict) else {}
    decisions = []
    used = 0
    for req in requests or []:
        if not isinstance(req, dict):
            decisions.append({"id": "", "action": "reject", "level": "none",
                              "reason": "invalid_request: not a mapping"})
            continue
        item = dict(req)
        item["_limits"] = limits
        decision = _decide(item, budget)
        decisions.append(decision)
        if decision["action"] != "reject":
            used += _as_int(req.get("context_tokens", req.get("tokens")), 0)
            used += _as_int(req.get("cache_tokens", req.get("kv_tokens")), 0)
    return {
        "ok": all(d["action"] != "reject" for d in decisions),
        "decisions": decisions,
        "budget": {"total": budget, "used": used,
                   "remaining": max(0, budget - used)},
        "request_count": len(decisions),
    }
