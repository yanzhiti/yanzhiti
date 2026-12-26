NAME = "route_channel_pressure_guard"
CAPABILITY = "为体验路由器在候选通道排序后按上下文压力、KV 缓存预算与通道近期失败证据计算通道级承载风险，输出可解释的候选过滤、降级顺序与最小探索保留决策。"
CONSUMER = "dual_model_gateway/experience_router.py"


def run(candidates: list[dict], context_signals: dict, channel_stats: dict | None = None, policy: dict | None = None) -> dict:
    policy = policy or {}
    threshold = float(policy.get("pressure_threshold", 0.8))
    explore_limit = max(0, int(policy.get("explore_limit", 1)))
    cache_budget = float(policy.get("kv_cache_budget", policy.get("cache_budget", 1.0)))
    failure_threshold = float(policy.get("failure_threshold", 3))

    pressure_map = {}
    if isinstance(context_signals, dict):
        for item in context_signals.get("channels", context_signals.get("channel_pressures", [])) or []:
            if isinstance(item, dict) and "id" in item:
                pressure_map[item["id"]] = item
        for key, value in context_signals.items():
            if isinstance(value, dict) and "pressure" in value:
                pressure_map[key] = value
    elif isinstance(context_signals, list):
        for item in context_signals:
            if isinstance(item, dict) and "id" in item:
                pressure_map[item["id"]] = item

    stats_map = channel_stats or {}
    records = []
    for index, candidate in enumerate(candidates or []):
        cid = candidate.get("id")
        signal = pressure_map.get(cid, {})
        stat = stats_map.get(cid, {}) if isinstance(stats_map, dict) else {}

        pressure = float(signal.get("pressure", candidate.get("pressure", context_signals.get("pressure", 0.0) if isinstance(context_signals, dict) else 0.0)))
        cache_cost = float(candidate.get("cache_cost", signal.get("cache_cost", 0.0)))
        failures = float(candidate.get("failures", stat.get("failures", 0)))
        cache_ratio = cache_cost / cache_budget if cache_budget > 0 else (1.0 if cache_cost > 0 else 0.0)

        high_pressure = pressure > threshold
        high_cache = cache_ratio > 1.0
        high_failures = failures >= failure_threshold and pressure >= threshold * 0.5
        risky = high_pressure or high_cache or high_failures

        risk_score = pressure * 0.5 + min(cache_ratio, 2.0) * 0.25 + min(failures, 10.0) * 0.05
        if high_pressure:
            risk_score += 1.0
        if high_cache:
            risk_score += 0.5

        records.append({
            "id": cid,
            "index": index,
            "risky": risky,
            "high_pressure": high_pressure,
            "risk_score": risk_score,
            "pressure": pressure,
            "cache_cost": cache_cost,
            "failures": failures,
        })

    executable_records = [r for r in records if not r["risky"]]
    degraded_records = [r for r in records if r["risky"]]
    all_high_risk = len(executable_records) == 0 and len(records) > 0

    executable_records.sort(key=lambda r: (r["risk_score"], r["index"]))
    degraded_records.sort(key=lambda r: (r["risk_score"], r["pressure"], r["index"]))

    exploration_records = []
    if all_high_risk and explore_limit > 0:
        exploration_records = degraded_records[:explore_limit]

    reasons = {}
    for r in degraded_records:
        if r["high_pressure"]:
            reasons[r["id"]] = "high_pressure"
        elif r["cache_cost"] > cache_budget:
            reasons[r["id"]] = "cache_budget_exceeded"
        else:
            reasons[r["id"]] = "recent_failures"

    return {
        "executable": [r["id"] for r in executable_records],
        "degraded": [r["id"] for r in degraded_records],
        "exploration": [r["id"] for r in exploration_records],
        "reasons": reasons,
        "all_high_risk": all_high_risk,
    }
