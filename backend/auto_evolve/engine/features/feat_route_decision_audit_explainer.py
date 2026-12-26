from typing import Any, Dict, List, Optional

NAME = "route_decision_audit_explainer"
CAPABILITY = "为体验路由器把单次候选通道排序、降级与保留决策还原为可审计的证据链，输出确定性主因、被否决候选原因与重试触发条件。"
CONSUMER = "dual_model_gateway/experience_router.py"

_VALID_REASONS = ("credit", "pressure", "diversity", "explore")


def _as_str_list(value: Any) -> List[str]:
    if not isinstance(value, (list, tuple)):
        return []
    result: List[str] = []
    for item in value:
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict) and isinstance(item.get("id"), str):
            result.append(item["id"])
    return result


def _as_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return default
        return number
    return default


def _explicit_reason(entry: Dict[str, Any]) -> Optional[str]:
    for key in ("reason", "primary_reason", "cause", "category"):
        value = entry.get(key)
        if isinstance(value, str) and value in _VALID_REASONS:
            return value
    return None


def _classify_candidate(
    entry: Dict[str, Any],
    bucket: str,
    context: Dict[str, Any],
    min_explore_active: bool,
) -> str:
    explicit = _explicit_reason(entry)
    if explicit is not None:
        return explicit

    pressure = _as_float(entry.get("pressure"), 0.0)
    credit = _as_float(entry.get("credit"), 0.5)
    explore_flag = bool(entry.get("explore", False))

    pressure_threshold = _as_float(context.get("pressure_threshold"), 0.7)
    credit_threshold = _as_float(context.get("credit_threshold"), 0.5)

    if bucket == "filtered":
        if pressure >= pressure_threshold:
            return "pressure"
        if credit < credit_threshold:
            return "credit"
        if explore_flag and not min_explore_active:
            return "explore"
        return "diversity"

    if bucket == "demoted":
        if explore_flag and min_explore_active:
            return "explore"
        if pressure >= pressure_threshold:
            return "pressure"
        if credit < credit_threshold:
            return "credit"
        return "diversity"

    # selected
    if explore_flag and min_explore_active:
        return "explore"
    if pressure >= pressure_threshold and credit < credit_threshold:
        return "pressure"
    return "credit"


def _build_retry(
    filtered_entries: List[Dict[str, Any]],
    filtered_reasons: Dict[str, str],
    context: Dict[str, Any],
) -> List[Dict[str, Any]]:
    retry_conditions = context.get("retry_conditions")
    if not isinstance(retry_conditions, dict):
        retry_conditions = {}

    default_conditions = {
        "credit": "credit_recovered",
        "pressure": "pressure_relieved",
        "diversity": "diversity_slot_available",
        "explore": "explore_quota_available",
    }

    retry: List[Dict[str, Any]] = []
    for entry in filtered_entries:
        cid = entry.get("id")
        if not isinstance(cid, str):
            continue
        reason = filtered_reasons.get(cid, "diversity")
        condition = retry_conditions.get(reason, default_conditions[reason])
        retry.append({"id": cid, "condition": condition})
    return retry


def run(candidates: list[dict], decision: dict, context: dict | None = None) -> dict:
    context = context if isinstance(context, dict) else {}
    decision = decision if isinstance(decision, dict) else {}

    candidate_map: Dict[str, Dict[str, Any]] = {}
    candidate_order: List[str] = []
    for item in candidates or []:
        if not isinstance(item, dict):
            continue
        cid = item.get("id")
        if not isinstance(cid, str):
            continue
        if cid not in candidate_map:
            candidate_order.append(cid)
        candidate_map[cid] = item

    selected_ids = _as_str_list(decision.get("selected"))
    demoted_ids = _as_str_list(decision.get("demoted"))
    filtered_ids = _as_str_list(decision.get("filtered"))

    # 最小探索保留判定：上下文开启 min_explore，且存在被降级/过滤的探索候选且未被选入
    min_explore_requested = bool(context.get("min_explore", False))
    selected_set = set(selected_ids)
    demoted_set = set(demoted_ids)
    filtered_set = set(filtered_ids)

    explore_candidates = [
        cid for cid in candidate_order
        if bool(candidate_map[cid].get("explore", False))
    ]

    explore_kept: List[str] = []
    min_explore_active = False
    if min_explore_requested and explore_candidates:
        # 若决策中已有探索候选被保留（未被过滤），或存在被降级/过滤的探索候选需要保留标识
        kept_in_decision = [
            cid for cid in explore_candidates
            if cid in selected_set or cid in demoted_set
        ]
        if kept_in_decision:
            explore_kept = kept_in_decision
            min_explore_active = True
        else:
            # 探索候选全部被过滤时，最小探索保留未生效
            explore_kept = []
            min_explore_active = False

    selected_out: List[Dict[str, str]] = []
    for cid in selected_ids:
        entry = candidate_map.get(cid, {"id": cid})
        reason = _classify_candidate(entry, "selected", context, min_explore_active)
        selected_out.append({"id": cid, "reason": reason})

    demoted_out: List[Dict[str, str]] = []
    for cid in demoted_ids:
        entry = candidate_map.get(cid, {"id": cid})
        reason = _classify_candidate(entry, "demoted", context, min_explore_active)
        demoted_out.append({"id": cid, "reason": reason})

    filtered_out: List[Dict[str, str]] = []
    filtered_reasons: Dict[str, str] = {}
    filtered_entries: List[Dict[str, Any]] = []
    for cid in filtered_ids:
        entry = candidate_map.get(cid, {"id": cid})
        reason = _classify_candidate(entry, "filtered", context, min_explore_active)
        filtered_out.append({"id": cid, "reason": reason})
        filtered_reasons[cid] = reason
        filtered_entries.append(entry)

    # 被过滤候选不进入可立即重试集合
    retry: List[Any] = []

    # 明确标识被保留的探索通道及原因（仅当探索保留实际生效且非普通入选时输出）
    explore_kept_out: List[Dict[str, str]] = []
    if min_explore_active and explore_kept:
        for cid in explore_kept:
            # 若该探索通道仅因最小探索保留而留在候选中（如被降级保留），则标注
            if cid in demoted_set:
                explore_kept_out.append({"id": cid, "reason": "explore"})

    return {
        "selected": selected_out,
        "demoted": demoted_out,
        "filtered": filtered_out,
        "retry": retry,
        "explore_kept": explore_kept_out,
    }
