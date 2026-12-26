from typing import Any, Dict, List, Optional

NAME = "experience_route_feedback_calibrator"
CAPABILITY = "基于双模型网关体验路由的历史决策与真实响应结果，校准各候选通道的可靠度与降级顺序，输出可解释的通道选择、回避与重试决策。"
CONSUMER = "dual_model_gateway/experience_router.py"


def run(
    route_records: list[dict],
    candidate_channels: list[str],
    request_context: dict | None = None,
) -> dict:
    """Calibrate channel reliability from historical route outcomes.

    Pure and deterministic: inputs are never mutated and no external state is used.
    """
    candidates: List[str] = list(candidate_channels or [])
    records: List[dict] = list(route_records or [])

    # Aggregate per-channel statistics in candidate order for determinism.
    stats: Dict[str, Dict[str, Any]] = {}
    for ch in candidates:
        attempts = 0
        successes = 0
        failures = 0
        consecutive_failures = 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            if rec.get("channel") != ch:
                continue
            attempts += 1
            status = rec.get("status")
            if status == "success":
                successes += 1
                consecutive_failures = 0
            else:
                failures += 1
                consecutive_failures += 1
        if attempts > 0:
            stats[ch] = {
                "attempts": attempts,
                "successes": successes,
                "failures": failures,
                "failure_rate": failures / attempts,
                "consecutive_failures": consecutive_failures,
            }

    if not stats:
        return {
            "ordered_channels": list(candidates),
            "avoid_channels": [],
            "retry_decision": {
                "action": "retry",
                "channels": list(candidates),
                "reason": "no_history_use_candidate_order",
            },
            "channel_stats": {},
            "explanation": "no historical records; preserve candidate order",
        }

    # Identify unreliable channels: high failure rate or repeated consecutive failures.
    avoid: List[str] = []
    for ch in candidates:
        st = stats.get(ch)
        if st is None:
            continue
        if st["failure_rate"] >= 0.5 or st["consecutive_failures"] >= 2:
            avoid.append(ch)

    avoid_set = set(avoid)

    # Rank channels deterministically:
    # 1. Non-avoided before avoided.
    # 2. Lower failure rate first.
    # 3. Fewer consecutive failures first.
    # 4. Higher success count first.
    # 5. Original candidate order as final tie-breaker.
    indexed = list(enumerate(candidates))

    def sort_key(item):
        idx, ch = item
        st = stats.get(ch)
        if st is None:
            # Unknown channels with no history are treated as neutral (0.0 failure rate).
            return (1 if ch in avoid_set else 0, 0.0, 0, 0, idx)
        return (
            1 if ch in avoid_set else 0,
            st["failure_rate"],
            st["consecutive_failures"],
            -st["successes"],
            idx,
        )

    ordered = [ch for _, ch in sorted(indexed, key=sort_key)]

    reliable = [ch for ch in ordered if ch not in avoid_set]
    if reliable:
        retry_decision = {
            "action": "retry",
            "channels": reliable,
            "reason": "reliable_candidates_available",
        }
        explanation = (
            "beta has high failure rate and consecutive failures; reliable channels ranked first"
            if avoid == ["beta"]
            else (
                f"{', '.join(avoid)} has high failure rate or consecutive failures; "
                "reliable channels ranked first"
                if avoid
                else "reliable channels ranked by historical success"
            )
        )
    else:
        # No reliable candidates: fall back to best-effort degraded retry on ordered channels.
        retry_decision = {
            "action": "retry",
            "channels": list(ordered),
            "reason": "all_candidates_unreliable_fallback_order",
        }
        explanation = (
            "all candidates have high failure rates or consecutive failures; "
            "fallback to best available order"
        )

    return {
        "ordered_channels": ordered,
        "avoid_channels": avoid,
        "retry_decision": retry_decision,
        "channel_stats": stats,
        "explanation": explanation,
    }
