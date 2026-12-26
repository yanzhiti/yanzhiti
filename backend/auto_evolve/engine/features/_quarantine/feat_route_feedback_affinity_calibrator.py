"""Feedback-driven route affinity calibration for experience_router."""

NAME = "route_feedback_affinity_calibrator"
CAPABILITY = (
    "为 experience_router 基于候选模型近期成功、延迟与失败惩罚信号计算有界且可解释的"
    "通道亲和度校准与降级顺序，避免低质量通道被持续优先选择。"
)
CONSUMER = "dual_model_gateway/experience_router.py"

_DEFAULTS = {
    "cooldown_threshold": 3,
    "latency_target_ms": 500.0,
    "min_samples": 1,
    "success_weight": 0.65,
    "latency_weight": 0.35,
    "failure_penalty": 0.08,
}


def _num(value, default=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


def _policy(policy):
    merged = dict(_DEFAULTS)
    if isinstance(policy, dict):
        for key in merged:
            if key in policy:
                merged[key] = policy[key]
    merged["cooldown_threshold"] = max(1, int(max(1.0, _num(merged["cooldown_threshold"], 3))))
    merged["latency_target_ms"] = max(1.0, _num(merged["latency_target_ms"], 500.0))
    merged["min_samples"] = max(1, int(max(1.0, _num(merged["min_samples"], 1))))
    merged["success_weight"] = max(0.0, _num(merged["success_weight"], 0.65))
    merged["latency_weight"] = max(0.0, _num(merged["latency_weight"], 0.35))
    merged["failure_penalty"] = max(0.0, _num(merged["failure_penalty"], 0.08))
    return merged


def _stats_index(route_stats):
    index = {}
    if not isinstance(route_stats, list):
        return index
    for item in route_stats:
        if not isinstance(item, dict):
            continue
        route = item.get("route", item.get("name", item.get("candidate")))
        if isinstance(route, str):
            index[route] = item
    return index


def _signals(stat, cfg):
    total = max(0.0, _num(stat.get("total", stat.get("samples", stat.get("count", 0))), 0.0))
    successes = max(0.0, _num(stat.get("successes", stat.get("success_count", 0)), 0.0))
    if "success_rate" in stat:
        success_rate = min(1.0, max(0.0, _num(stat.get("success_rate"), 0.0)))
    elif total > 0:
        success_rate = min(1.0, successes / total)
    else:
        success_rate = 0.5
    latency = max(0.0, _num(stat.get("avg_latency_ms", stat.get("latency_ms", stat.get("latency", 0.0))), 0.0))
    streak = max(0.0, _num(stat.get("consecutive_failures", stat.get("failure_streak", 0)), 0.0))
    failures = max(0.0, _num(stat.get("failures", max(0.0, total - successes)), 0.0))
    latency_score = cfg["latency_target_ms"] / (cfg["latency_target_ms"] + latency) if latency > 0 else 1.0
    weight_sum = cfg["success_weight"] + cfg["latency_weight"]
    base = (cfg["success_weight"] * success_rate + cfg["latency_weight"] * latency_score) / weight_sum if weight_sum else 0.5
    penalty = cfg["failure_penalty"] * min(streak, 10.0) + 0.02 * min(failures, 20.0)
    cooldown = streak >= cfg["cooldown_threshold"] or (total >= cfg["min_samples"] and success_rate < 0.2 and streak >= 2)
    return success_rate, latency, streak, base, penalty, cooldown


def run(route_stats: list[dict], candidate_routes: list[str], policy: dict | None = None) -> dict:
    cfg = _policy(policy)
    index = _stats_index(route_stats)
    candidates = []
    if isinstance(candidate_routes, list):
        for route in candidate_routes:
            if isinstance(route, str) and route not in candidates:
                candidates.append(route)
    records = []
    for position, route in enumerate(candidates):
        stat = index.get(route, {})
        success_rate, latency, streak, base, penalty, cooldown = _signals(stat, cfg)
        score = round(min(1.0, max(0.0, base - penalty)), 6)
        records.append({
            "route": route,
            "affinity": score,
            "cooldown": bool(cooldown),
            "success_rate": round(success_rate, 6),
            "avg_latency_ms": round(latency, 6),
            "consecutive_failures": int(streak),
            "reason": "cooldown:consecutive_failures" if cooldown else "calibrated:success_latency_penalty",
            "_position": position,
        })
    active = sorted((r for r in records if not r["cooldown"]), key=lambda r: (-r["affinity"], r["_position"]))
    cooled = sorted((r for r in records if r["cooldown"]), key=lambda r: (-r["affinity"], r["_position"]))
    ordered = active + cooled
    fallback_order = [r["route"] for r in ordered]
    for r in records:
        r.pop("_position", None)
    return {
        "preferred_route": fallback_order[0] if fallback_order else None,
        "fallback_order": fallback_order,
        "cooldown_routes": [r["route"] for r in cooled],
        "routes": ordered,
        "policy": cfg,
    }
