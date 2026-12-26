NAME = "experience_route_policy_planner"
CAPABILITY = "根据经验样本的相似度、质量、时效与路由反馈，为双模型网关规划可解释的经验注入、降级或跳过策略并控制提示词预算"
CONSUMER = "dual_model_gateway/experience_router.py"


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _evaluate(exp, context):
    eid = str(exp.get("id", exp.get("experience_id", "")))
    sim = _clamp(_num(exp.get("similarity", exp.get("score", 0.0))))
    quality = _clamp(_num(exp.get("quality", exp.get("quality_score", 0.5)), 0.5))
    age = max(0.0, _num(exp.get("age_hours", exp.get("age", 0.0))))
    half_life = max(1.0, _num(context.get("half_life_hours", 168.0), 168.0))
    freshness = 0.5 ** (age / half_life)
    feedback = _num(exp.get("feedback", exp.get("route_feedback", 0.0)))
    if isinstance(exp.get("feedback"), str):
        feedback = {"positive": 1.0, "negative": -1.0}.get(exp["feedback"], 0.0)
    feedback = _clamp(feedback, -1.0, 1.0)
    tokens = max(1, int(max(1.0, _num(exp.get("tokens", exp.get("cost", 100)), 100))))
    score = round(0.45 * sim + 0.30 * quality + 0.15 * freshness + 0.10 * feedback, 6)
    reasons = []
    if quality < 0.35:
        reasons.append("low_quality")
    if freshness < 0.25:
        reasons.append("stale")
    if feedback < -0.2 or exp.get("negative_feedback", False):
        reasons.append("negative_feedback")
        score = round(score - 0.25, 6)
    if sim < 0.2:
        reasons.append("low_similarity")
    if not reasons:
        reasons.append("matched_high_value" if score >= 0.55 else "moderate_value")
    return {"id": eid, "score": score, "tokens": tokens, "reasons": reasons,
            "hard_skip": quality < 0.2 or freshness < 0.1 or feedback <= -0.8}


def run(experiences: list[dict], query_context: dict, budget: dict | None = None) -> dict:
    context = query_context if isinstance(query_context, dict) else {}
    limits = budget if isinstance(budget, dict) else {}
    max_tokens = max(0, int(_num(limits.get("max_tokens", limits.get("tokens", 1000)), 1000)))
    max_items = max(0, int(_num(limits.get("max_items", 5), 5)))
    min_score = _num(limits.get("min_score", context.get("min_score", 0.35)), 0.35)
    items = [_evaluate(e, context) for e in (experiences or []) if isinstance(e, dict)]
    items.sort(key=lambda x: (-x["score"], x["tokens"], x["id"]))
    selected, downgraded, skipped = [], [], []
    used = 0
    for item in items:
        entry = {"id": item["id"], "score": item["score"], "tokens": item["tokens"],
                 "reasons": list(item["reasons"])}
        if item["hard_skip"] or item["score"] < min_score - 0.15:
            entry["action"] = "skip"
            skipped.append(entry)
        elif len(selected) < max_items and used + item["tokens"] <= max_tokens:
            entry["action"] = "inject"
            entry["priority"] = len(selected)
            used += item["tokens"]
            selected.append(entry)
        elif item["score"] >= min_score and item["tokens"] <= max_tokens:
            entry["action"] = "downgrade"
            entry["reasons"] = entry["reasons"] + ["budget_or_quota_deferred"]
            downgraded.append(entry)
        else:
            entry["action"] = "skip"
            entry["reasons"] = entry["reasons"] + ["budget_exceeded"]
            skipped.append(entry)
    return {"strategy": "inject" if selected else ("downgrade" if downgraded else "skip"),
            "selected": selected, "downgraded": downgraded, "skipped": skipped,
            "used_tokens": used, "budget_tokens": max_tokens,
            "explanation": f"inject={len(selected)},downgrade={len(downgraded)},skip={len(skipped)},tokens={used}/{max_tokens}"}
