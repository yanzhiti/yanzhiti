# -*- coding: utf-8 -*-
"""Deterministic token-budget planning for KV-cache segment retention.

Pure function used by ``dual_model_gateway/kv_cache_compressor.py`` before
pruning/merging: allocates a hard token budget across context segments by
priority and recency, never exceeding the budget and never mutating inputs.
"""

NAME = "kv_cache_budget_planner"
CAPABILITY = (
    "根据上下文片段的优先级、时效性与 token 成本规划 KV 缓存压缩保留预算，"
    "在预算内最大化保留高价值上下文并输出可解释的逐段压缩决策"
)
CONSUMER = (
    "dual_model_gateway/kv_cache_compressor.py KVCacheCompressor.prune 在剪枝前调用 "
    "feature_registry.call(\"kv_cache_budget_planner\", ...) 获取保留预算分配"
)


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def run(segments: list[dict], token_budget: int, strategy: str = "balanced") -> dict:
    try:
        budget = int(token_budget)
    except (TypeError, ValueError):
        budget = 0
    if budget < 0:
        budget = 0
    segs = []
    for idx, seg in enumerate(segments or []):
        if not isinstance(seg, dict):
            continue
        sid = str(seg.get("id") or seg.get("segment_id") or idx)
        tokens = max(0, int(_num(seg.get("tokens", seg.get("token_count", 0)), 0)))
        priority = max(0.0, min(1.0, _num(seg.get("priority"), 0.5)))
        recency = max(0.0, min(1.0, _num(seg.get("recency"), 1.0)))
        if strategy == "recency":
            score = 0.4 * priority + 0.6 * recency
        elif strategy == "priority":
            score = 0.9 * priority + 0.1 * recency
        else:
            score = 0.65 * priority + 0.35 * recency
        segs.append({"id": sid, "tokens": tokens, "score": round(score, 6)})

    ordered = sorted(segs, key=lambda s: (-s["score"], s["id"]))
    remaining = budget
    decisions = []
    for seg in ordered:
        if seg["tokens"] <= 0:
            decisions.append({"id": seg["id"], "action": "drop", "keep_tokens": 0,
                              "reason": "empty_segment"})
            continue
        if remaining >= seg["tokens"]:
            remaining -= seg["tokens"]
            decisions.append({"id": seg["id"], "action": "keep",
                              "keep_tokens": seg["tokens"],
                              "reason": "within_budget"})
            continue
        if remaining > 0:
            keep = remaining
            remaining = 0
            decisions.append({"id": seg["id"], "action": "compress",
                              "keep_tokens": keep,
                              "reason": f"partial_budget: {keep}/{seg['tokens']}"})
            continue
        decisions.append({"id": seg["id"], "action": "drop", "keep_tokens": 0,
                          "reason": "budget_exhausted"})

    used = sum(d["keep_tokens"] for d in decisions)
    return {
        "ok": used <= budget,
        "decisions": decisions,
        "used_tokens": used,
        "token_budget": budget,
        "remaining_tokens": max(0, budget - used),
        "strategy": strategy if strategy in ("balanced", "priority", "recency") else "balanced",
    }
