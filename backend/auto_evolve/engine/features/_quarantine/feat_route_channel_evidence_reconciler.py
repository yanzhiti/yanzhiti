from typing import Any, Dict, List

NAME = "route_channel_evidence_reconciler"
CAPABILITY = "为 experience_router 在候选通道排序前把历史路由反馈、近期失败证据与上下文压力对齐到具体通道与任务特征，识别被误伤或证据过期的通道并输出可解释的候选资格与探索保留决策。"
CONSUMER = "dual_model_gateway/experience_router.py"


def run(channel_stats: list[dict], recent_outcomes: list[dict], task_context: dict, now_ts: float) -> dict:
    channels: List[str] = []
    seen = set()
    for stat in channel_stats or []:
        if isinstance(stat, dict):
            ch = stat.get("channel")
            if ch is not None and ch not in seen:
                seen.add(ch)
                channels.append(ch)

    if not channels:
        return {"eligible": [], "limited": [], "explore": [], "reasons": {}}

    task_type = (task_context or {}).get("task_type")
    pressure = (task_context or {}).get("pressure", 0.0)
    try:
        pressure_val = float(pressure)
    except (TypeError, ValueError):
        pressure_val = 0.0

    max_age = (task_context or {}).get("max_evidence_age", 60.0)
    try:
        max_age_val = float(max_age)
    except (TypeError, ValueError):
        max_age_val = 60.0

    pressure_threshold = (task_context or {}).get("pressure_threshold", 0.5)
    try:
        pressure_threshold_val = float(pressure_threshold)
    except (TypeError, ValueError):
        pressure_threshold_val = 0.5

    outcomes_by_channel: Dict[Any, List[dict]] = {ch: [] for ch in channels}
    for outcome in recent_outcomes or []:
        if isinstance(outcome, dict):
            ch = outcome.get("channel")
            if ch in outcomes_by_channel:
                outcomes_by_channel[ch].append(outcome)

    eligible: List[str] = []
    limited: List[str] = []
    explore: List[str] = []
    reasons: Dict[str, str] = {}

    for ch in channels:
        matching_failures = []
        cross_task_failures = []
        stale_failures = []
        pressure_mismatch_failures = []

        for outcome in outcomes_by_channel[ch]:
            if outcome.get("ok", True) is not False:
                continue
            ts = outcome.get("ts", now_ts)
            try:
                age = float(now_ts) - float(ts)
            except (TypeError, ValueError):
                age = 0.0
            is_fresh = age <= max_age_val
            same_task = outcome.get("task_type") == task_type
            outcome_pressure = outcome.get("pressure")
            if outcome_pressure is None:
                pressure_match = True
            else:
                try:
                    op = float(outcome_pressure)
                    pressure_match = (op >= pressure_threshold_val) == (pressure_val >= pressure_threshold_val)
                except (TypeError, ValueError):
                    pressure_match = True

            if not is_fresh:
                stale_failures.append(outcome)
            elif not same_task:
                cross_task_failures.append(outcome)
            elif not pressure_match:
                pressure_mismatch_failures.append(outcome)
            else:
                matching_failures.append(outcome)

        if cross_task_failures:
            limited.append(ch)
            reasons[ch] = "cross_task_scope"
            explore.append(ch)
        elif stale_failures and not matching_failures:
            eligible.append(ch)
            reasons[ch] = "stale_evidence"
        elif matching_failures:
            eligible.append(ch)
            reasons[ch] = "fresh_scope_match"
        elif pressure_mismatch_failures:
            eligible.append(ch)
            reasons[ch] = "pressure_scope_mismatch"
        else:
            eligible.append(ch)
            reasons[ch] = "no_matching_failure"

    if not eligible and limited:
        explore = limited[:1]

    return {
        "eligible": eligible,
        "limited": limited,
        "explore": explore,
        "reasons": reasons,
    }
