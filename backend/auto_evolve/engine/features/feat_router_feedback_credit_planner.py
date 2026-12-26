NAME = "router_feedback_credit_planner"
CAPABILITY = "为 experience_router 将历史路由结果与反馈信号转化为通道级信用画像，输出可解释的通道优先级、探索保留与降级顺序，避免仅按静态亲和度重复选择低收益通道。"
CONSUMER = "dual_model_gateway/experience_router.py"


def _clamp(value, low=0.0, high=1.0):
    if value < low:
        return low
    if value > high:
        return high
    return value


def _finite_float(value, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def run(route_history: list[dict], channel_features: dict[str, dict] | None = None, exploration_budget: float = 0.1) -> dict:
    features = channel_features if isinstance(channel_features, dict) else {}
    history = route_history if isinstance(route_history, list) else []

    channels = []
    seen = set()
    grouped = {}

    for item in history:
        if not isinstance(item, dict):
            continue
        channel = item.get("channel")
        if channel is None:
            continue
        key = str(channel)
        if key not in seen:
            seen.add(key)
            channels.append(channel)
            grouped[key] = []
        grouped[key].append(item)

    for channel in features:
        key = str(channel)
        if key not in seen:
            seen.add(key)
            channels.append(channel)
            grouped[key] = []

    budget = _clamp(_finite_float(exploration_budget, 0.1), 0.0, 1.0)
    profiles = {}

    for channel in channels:
        key = str(channel)
        records = grouped.get(key, [])
        info = features.get(channel)
        if not isinstance(info, dict):
            info = features.get(key, {})
        if not isinstance(info, dict):
            info = {}

        available = info.get("available", True) is not False
        total = len(records)
        successes = 0
        quality_sum = 0.0
        latency_values = []
        cost_values = []
        consecutive_failures = 0

        for record in records:
            success = bool(record.get("success", False))
            if success:
                successes += 1
                consecutive_failures = 0
            else:
                consecutive_failures += 1

            default_quality = 1.0 if success else 0.0
            quality = _clamp(_finite_float(record.get("quality"), default_quality))
            quality_sum += quality

            if "latency" in record:
                latency_values.append(max(0.0, _finite_float(record.get("latency"), 0.0)))
            if "cost" in record:
                cost_values.append(max(0.0, _finite_float(record.get("cost"), 0.0)))

        success_rate = successes / total if total else 0.0
        avg_quality = quality_sum / total if total else 0.5
        avg_latency = sum(latency_values) / len(latency_values) if latency_values else 1.0
        avg_cost = sum(cost_values) / len(cost_values) if cost_values else 1.0

        latency_penalty = avg_latency / (avg_latency + 5.0) if avg_latency > 0 else 0.0
        cost_penalty = avg_cost / (avg_cost + 5.0) if avg_cost > 0 else 0.0

        credit = (
            0.5 * success_rate
            + 0.35 * avg_quality
            + 0.1 * (1.0 - latency_penalty)
            + 0.05 * (1.0 - cost_penalty)
        )
        if total == 0:
            credit = 0.5
        credit = _clamp(credit)

        demoted = (not available) or consecutive_failures >= 2 or (total >= 2 and success_rate < 0.25)

        profiles[key] = {
            "channel": channel,
            "credit": credit,
            "success_rate": success_rate,
            "consecutive_failures": consecutive_failures,
            "available": available,
            "demoted": demoted,
            "total": total,
        }

    normal = [p for p in profiles.values() if not p["demoted"]]
    demoted_list = [p for p in profiles.values() if p["demoted"]]

    normal.sort(key=lambda p: (-round(p["credit"], 12), -p["success_rate"], str(p["channel"])))
    demoted_list.sort(key=lambda p: (p["available"] is False, -p["consecutive_failures"], round(p["credit"], 12), str(p["channel"])))

    exploration = []
    if budget > 0 and len(normal) > 1:
        explore_count = int(len(normal) * budget + 1e-9)
        if explore_count <= 0 and budget >= 0.2:
            explore_count = 1
        explore_count = min(explore_count, len(normal) - 1)
        if explore_count > 0:
            candidates = sorted(normal, key=lambda p: (round(p["credit"], 12), str(p["channel"])))
            chosen = candidates[:explore_count]
            chosen_keys = {str(p["channel"]) for p in chosen}
            exploration = [p["channel"] for p in normal if str(p["channel"]) in chosen_keys]
            normal = [p for p in normal if str(p["channel"]) not in chosen_keys]

    order = [p["channel"] for p in normal] + exploration + [p["channel"] for p in demoted_list]
    demote = [p["channel"] for p in demoted_list]

    return {
        "order": order,
        "exploration": exploration,
        "demote": demote,
    }
