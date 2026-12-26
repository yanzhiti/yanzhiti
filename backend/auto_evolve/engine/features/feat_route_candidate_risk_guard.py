"""Pre-ranking candidate risk guard for experience_router."""

from typing import Any, Dict, List, Optional

NAME = "route_candidate_risk_guard"
CAPABILITY = "为 experience_router 在生成候选通道排序前按任务类型、上下文压力与通道近期失败模式评估候选适配风险，输出确定性的候选过滤、降级与最小探索保留决策。"
CONSUMER = "dual_model_gateway/experience_router.py"

_HIGH_PRESSURE_LEVELS = {"high", "critical", "severe", "extreme"}
_PRESSURE_DEMOTE_THRESHOLD = 0.75
_PRESSURE_FILTER_THRESHOLD = 0.9
_FAILURE_DEMOTE_THRESHOLD = 2
_FAILURE_FILTER_THRESHOLD = 3
_HIGH_PRESSURE_FAILURE_DEMOTE = 1


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _pressure_level(pressure: Optional[Dict[str, Any]]) -> str:
    if not isinstance(pressure, dict):
        return ""
    return str(pressure.get("level", "")).strip().lower()


def _pressure_score(pressure: Optional[Dict[str, Any]]) -> float:
    if not isinstance(pressure, dict):
        return 0.0
    for key in ("score", "value", "ratio", "pressure"):
        if key in pressure:
            return _as_float(pressure.get(key), 0.0)
    level = _pressure_level(pressure)
    if level in _HIGH_PRESSURE_LEVELS:
        return 0.8
    if level in {"medium", "moderate", "elevated"}:
        return 0.5
    if level in {"low", "normal", "none"}:
        return 0.1
    return 0.0


def _is_high_pressure(pressure: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(pressure, dict):
        return False
    if _pressure_level(pressure) in _HIGH_PRESSURE_LEVELS:
        return True
    return _pressure_score(pressure) >= _PRESSURE_DEMOTE_THRESHOLD


def _candidate_id(candidate: Dict[str, Any], fallback: str) -> str:
    if not isinstance(candidate, dict):
        return fallback
    for key in ("id", "channel_id", "name", "channel"):
        if key in candidate and candidate[key] is not None:
            return str(candidate[key])
    return fallback


def _candidate_capabilities(candidate: Dict[str, Any]) -> List[str]:
    if not isinstance(candidate, dict):
        return []
    caps = candidate.get("capabilities")
    if caps is None:
        caps = candidate.get("capability")
    return [str(item).strip().lower() for item in _as_list(caps) if str(item).strip()]


def _required_capabilities(task_profile: Dict[str, Any]) -> List[str]:
    if not isinstance(task_profile, dict):
        return []
    required = task_profile.get("required_capabilities")
    if required is None:
        required = task_profile.get("capabilities")
    result = [str(item).strip().lower() for item in _as_list(required) if str(item).strip()]
    if not result and task_profile.get("task_type") is not None:
        task_type = str(task_profile.get("task_type")).strip().lower()
        if task_type:
            result = [task_type]
    return result


def _task_type(task_profile: Dict[str, Any]) -> str:
    if not isinstance(task_profile, dict) or task_profile.get("task_type") is None:
        return ""
    return str(task_profile.get("task_type")).strip().lower()


def _is_capability_incompatible(
    candidate: Dict[str, Any],
    task_profile: Dict[str, Any],
    required: List[str],
    task_type: str,
) -> bool:
    if not isinstance(candidate, dict):
        return True
    if candidate.get("compatible") is False or candidate.get("enabled") is False:
        return True
    if candidate.get("disabled") is True or candidate.get("blocked") is True:
        return True

    caps = _candidate_capabilities(candidate)
    if required and not set(required).issubset(set(caps)):
        return True

    supported_types = candidate.get("task_types")
    if supported_types is None:
        supported_types = candidate.get("supported_task_types")
    if supported_types is not None and task_type:
        normalized_types = [str(item).strip().lower() for item in _as_list(supported_types)]
        if task_type not in normalized_types:
            return True

    incompatible_types = candidate.get("incompatible_task_types")
    if incompatible_types is not None and task_type:
        normalized_incompatible = [
            str(item).strip().lower() for item in _as_list(incompatible_types)
        ]
        if task_type in normalized_incompatible:
            return True

    return False


def _stat_for_channel(channel_stats: Any, cid: str, index: int) -> Dict[str, Any]:
    if isinstance(channel_stats, dict):
        value = channel_stats.get(cid)
        return value if isinstance(value, dict) else {}
    if isinstance(channel_stats, (list, tuple)):
        for item in channel_stats:
            if not isinstance(item, dict):
                continue
            item_id = item.get("id", item.get("channel_id", item.get("name")))
            if item_id is not None and str(item_id) == cid:
                return item
        if 0 <= index < len(channel_stats) and isinstance(channel_stats[index], dict):
            return channel_stats[index]
    return {}


def _consecutive_failures(stat: Dict[str, Any], candidate: Dict[str, Any]) -> int:
    for source in (stat, candidate):
        if not isinstance(source, dict):
            continue
        for key in ("consecutive_failures", "consecutive_failure_count", "failure_streak"):
            if key in source:
                return max(0, _as_int(source.get(key), 0))
    return 0


def _failure_signature(stat: Dict[str, Any], candidate: Dict[str, Any]) -> str:
    for source in (stat, candidate):
        if not isinstance(source, dict):
            continue
        for key in ("last_failure_signature", "failure_signature", "last_error_signature"):
            value = source.get(key)
            if value:
                return str(value)
    return ""


def _is_blocked(stat: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
    for source in (stat, candidate):
        if not isinstance(source, dict):
            continue
        if source.get("blocked") is True or source.get("circuit_open") is True:
            return True
        if source.get("block_state") in {"blocked", "open", "locked"}:
            return True
    return False


def run(
    task_profile: dict,
    candidates: list,
    channel_stats: dict,
    pressure: dict | None = None,
) -> dict:
    """Classify each candidate into keep, demote, or filter deterministically."""
    task_profile = task_profile if isinstance(task_profile, dict) else {}
    candidate_list = list(candidates) if isinstance(candidates, (list, tuple)) else []
    required = _required_capabilities(task_profile)
    task_type = _task_type(task_profile)
    high_pressure = _is_high_pressure(pressure)
    pressure_score = _pressure_score(pressure)

    keep: List[str] = []
    demote: List[str] = []
    filter_list: List[str] = []
    reasons: Dict[str, List[str]] = {}
    seen_ids = set()

    ordered_candidates = []
    for index, candidate in enumerate(candidate_list):
        fallback = str(index)
        cid = _candidate_id(candidate, fallback)
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        ordered_candidates.append((cid, candidate, index))

    for cid, candidate, index in ordered_candidates:
        stat = _stat_for_channel(channel_stats, cid, index)
        failures = _consecutive_failures(stat, candidate)
        signature = _failure_signature(stat, candidate)
        candidate_reasons: List[str] = []

        incompatible = _is_capability_incompatible(
            candidate, task_profile, required, task_type
        )
        failure_blocked = (
            failures >= _FAILURE_FILTER_THRESHOLD
            or _is_blocked(stat, candidate)
            or bool(stat.get("same_source_blocked")) or bool(candidate.get("same_source_blocked"))
        )

        if incompatible:
            if required and not set(required).issubset(set(_candidate_capabilities(candidate))):
                candidate_reasons.append("capability_mismatch")
            else:
                candidate_reasons.append("task_type_incompatible")
        if failure_blocked:
            if _is_blocked(stat, candidate):
                candidate_reasons.append("channel_blocked")
            else:
                candidate_reasons.append("consecutive_failure_block")
            if signature:
                candidate_reasons.append("failure_signature:" + signature)

        if candidate_reasons:
            filter_list.append(cid)
            reasons[cid] = candidate_reasons
            continue

        demote_reasons: List[str] = []
        if failures >= _FAILURE_DEMOTE_THRESHOLD:
            demote_reasons.append("recent_failure_pattern")
        elif high_pressure and failures >= _HIGH_PRESSURE_FAILURE_DEMOTE:
            demote_reasons.append("pressure_with_recent_failure")
        if pressure_score >= _PRESSURE_FILTER_THRESHOLD:
            demote_reasons.append("extreme_context_pressure")
        elif pressure_score >= _PRESSURE_DEMOTE_THRESHOLD:
            demote_reasons.append("high_context_pressure")

        if demote_reasons:
            demote.append(cid)
            reasons[cid] = demote_reasons
        else:
            keep.append(cid)
            reasons[cid] = ["task_capability_match"]

    explore: Optional[str] = None
    if not keep:
        if demote:
            explore = demote[0]
            reasons[explore] = reasons.get(explore, []) + ["minimal_exploration_from_demote"]
        elif filter_list:
            explore = filter_list[0]
            reasons[explore] = reasons.get(explore, []) + ["minimal_exploration_from_filter"]

    return {
        "keep": keep,
        "demote": demote,
        "filter": filter_list,
        "explore": explore,
    }
