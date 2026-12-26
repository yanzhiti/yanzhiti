NAME = "route_candidate_diversity_guard"
CAPABILITY = "为体验路由器在候选通道排序后提供确定性的多样性重排与降级护栏，避免单一通道或同源失败通道垄断候选列表并保留可解释的探索通道。"
CONSUMER = "dual_model_gateway/experience_router.py 的候选通道路由与降级排序函数（在信用排序之后、返回最终候选顺序之前调用）"


def _norm(value):
    return str(value).strip() if value is not None else ""


def _channel_of(item):
    if isinstance(item, dict):
        for key in ("channel", "channel_id", "route", "name", "id"):
            if item.get(key) is not None and _norm(item.get(key)):
                return _norm(item.get(key))
    return _norm(item)


def _stat_for(channel, stats):
    if not isinstance(stats, dict):
        return {}
    value = stats.get(channel)
    if isinstance(value, dict):
        return value
    return {}


def _is_blocked(channel, item, stats, constraints):
    stat = _stat_for(channel, stats)
    if isinstance(item, dict) and (item.get("blocked") or item.get("is_blocked")):
        return True
    if stat.get("blocked") or stat.get("is_blocked") or stat.get("disabled"):
        return True
    blocked_list = constraints.get("blocked_channels", []) if isinstance(constraints, dict) else []
    if isinstance(blocked_list, (list, tuple, set)) and channel in {_norm(x) for x in blocked_list}:
        return True
    budget = constraints.get("failure_budget", 3) if isinstance(constraints, dict) else 3
    try:
        budget = max(1, int(budget))
    except (TypeError, ValueError):
        budget = 3
    consecutive = stat.get("consecutive_failures", stat.get("recent_failures", stat.get("failures", 0)))
    try:
        consecutive = int(consecutive or 0)
    except (TypeError, ValueError):
        consecutive = 0
    return consecutive >= budget


def _family_of(channel, item, stats):
    if isinstance(item, dict) and item.get("family"):
        return _norm(item.get("family"))
    stat = _stat_for(channel, stats)
    if stat.get("family"):
        return _norm(stat.get("family"))
    return channel.split(":")[0].split("/")[0]


def _is_healthy(channel, item, stats, constraints):
    if _is_blocked(channel, item, stats, constraints):
        return False
    stat = _stat_for(channel, stats)
    if stat.get("healthy") is False or stat.get("available") is False:
        return False
    return True


def run(candidates: list[dict], channel_stats: dict, constraints: dict | None = None) -> dict:
    constraints = constraints if isinstance(constraints, dict) else {}
    raw_list = list(candidates) if isinstance(candidates, (list, tuple)) else []
    stats = channel_stats if isinstance(channel_stats, dict) else {}
    last_success = _norm(constraints.get("last_success_channel", constraints.get("last_success", "")))
    seen = set()
    unique_items = []
    for item in raw_list:
        ch = _channel_of(item)
        if ch and ch not in seen:
            seen.add(ch)
            unique_items.append((ch, item))

    blocked = [(ch, it) for ch, it in unique_items if _is_blocked(ch, it, stats, constraints)]
    allowed = [(ch, it) for ch, it in unique_items if not _is_blocked(ch, it, stats, constraints)]
    healthy = [(ch, it) for ch, it in allowed if _is_healthy(ch, it, stats, constraints)]
    degraded = [(ch, it) for ch, it in allowed if not _is_healthy(ch, it, stats, constraints)]

    ordered = []
    reasons = {}
    used_families = set()

    def take_from(pool, reason):
        for pair in pool:
            if pair not in ordered:
                ordered.append(pair)
                reasons[pair[0]] = reason
                used_families.add(_family_of(pair[0], pair[1], stats))
                return True
        return False

    # Prefer a healthy alternative over repeating the last successful channel when available.
    if last_success and len(healthy) > 1:
        for pair in healthy:
            if pair[0] != last_success and _family_of(pair[0], pair[1], stats) not in used_families:
                ordered.append(pair)
                reasons[pair[0]] = "healthy_alternative_first"
                used_families.add(_family_of(pair[0], pair[1], stats))
                break

    while True:
        progressed = False
        for pool, reason in ((healthy, "healthy_diverse"), (degraded, "degraded_fallback")):
            for pair in pool:
                if pair in ordered:
                    continue
                fam = _family_of(pair[0], pair[1], stats)
                if fam not in used_families or len(ordered) >= len(healthy) + len(degraded) - 1:
                    ordered.append(pair)
                    reasons[pair[0]] = reason if fam not in used_families else "family_repeat_fallback"
                    used_families.add(fam)
                    progressed = True
                    break
            if progressed:
                break
        if not progressed:
            break

    # Append blocked channels at the tail so no routable candidate is lost, never in auto-retry.
    for pair in blocked:
        ordered.append(pair)
        reasons[pair[0]] = "blocked_tail_excluded"

    ordered_channels = [ch for ch, _ in ordered]
    auto_retry = [ch for ch, it in ordered if not _is_blocked(ch, it, stats, constraints)][:3]
    # Ensure primary is never a blocked channel and diversify against last_success monopoly.
    primary = ordered_channels[0] if ordered_channels else None
    if primary is not None and _is_blocked(primary, dict(ordered)[primary] if isinstance(dict(ordered)[primary], dict) else {}, stats, constraints):
        primary = next((ch for ch in ordered_channels if ch in auto_retry), None)

    return {
        "primary_channel": primary,
        "ordered_candidates": ordered_channels,
        "candidates": [it for _, it in ordered],
        "auto_retry_sequence": auto_retry,
        "exploration_channel": next((ch for ch in auto_retry if ch != primary and ch != last_success), None),
        "reasons": {ch: reasons.get(ch, "unspecified") for ch in ordered_channels},
        "excluded_channels": [ch for ch, _ in blocked],
        "reason_codes": [reasons.get(ch, "unspecified") for ch in ordered_channels],
    }
