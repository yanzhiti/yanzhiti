from collections import defaultdict
from typing import Any, Dict, List, Optional

NAME = "processor_replay_admission_planner"
CAPABILITY = "为 core/processor.py 在契约诊断、最小修复与异常归因之后统一裁定原始载荷或修复后载荷的处理准入、重放条件与批次隔离顺序，避免可修复载荷被误拒或不可重放载荷反复进入处理。"
CONSUMER = "core/processor.py"


def _stable_key(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool:" + ("true" if value else "false")
    if isinstance(value, (int, float)):
        return "num:" + repr(value)
    if isinstance(value, str):
        return "str:" + value
    if isinstance(value, dict):
        parts = []
        for key in sorted(value.keys(), key=lambda k: repr(k)):
            parts.append(repr(key) + ":" + _stable_key(value[key]))
        return "dict:{" + ",".join(parts) + "}"
    if isinstance(value, (list, tuple)):
        return "list:[" + ",".join(_stable_key(item) for item in value) + "]"
    return type(value).__name__ + ":" + repr(value)


def _index_by_id(items: Any) -> Dict[str, List[dict]]:
    result: Dict[str, List[dict]] = defaultdict(list)
    if not isinstance(items, list):
        return result
    for item in items:
        if isinstance(item, dict) and "id" in item:
            result[_stable_key(item["id"])].append(item)
    return result


def _take_report(
    indexed: Dict[str, List[dict]],
    used: Dict[str, int],
    payload_id: Any,
) -> dict:
    key = _stable_key(payload_id)
    entries = indexed.get(key, [])
    position = used.get(key, 0)
    if position < len(entries):
        used[key] = position + 1
        return entries[position]
    return {}


def _is_successful_history_match(
    history: Any,
    payload_id: Any,
    original: Any,
    candidate: Any,
) -> bool:
    if not isinstance(history, list):
        return False

    candidate_signature = _stable_key(candidate)
    original_signature = _stable_key(original)
    id_key = _stable_key(payload_id)

    for entry in history:
        if not isinstance(entry, dict):
            continue
        if entry.get("succeeded") is not True:
            continue
        if "payload_id" in entry and _stable_key(entry["payload_id"]) != id_key:
            continue
        if "payload_id" not in entry and "id" in entry:
            if _stable_key(entry["id"]) != id_key:
                continue

        has_normalized = "normalized_payload" in entry
        has_original = "payload" in entry or "original_payload" in entry

        if has_normalized:
            if _stable_key(entry["normalized_payload"]) == candidate_signature:
                return True
            continue

        if has_original:
            recorded_original = entry.get("original_payload", entry.get("payload"))
            recorded_signature = _stable_key(recorded_original)
            if recorded_signature == candidate_signature:
                return True
            if recorded_signature == original_signature and candidate_signature == original_signature:
                return True
            continue

        if "result" in entry and _stable_key(entry["result"]) == candidate_signature:
            return True

    return False


def run(
    payloads: list[dict],
    contract_reports: list[dict],
    repair_plans: list[dict],
    anomaly_explanations: list[dict],
    replay_history: Optional[list[dict]] = None,
) -> dict:
    result = {
        "process": [],
        "replay": [],
        "pending_upstream": [],
        "rejected": [],
        "dedup_skipped": [],
    }

    if not isinstance(payloads, list):
        return result

    report_index = _index_by_id(contract_reports)
    plan_index = _index_by_id(repair_plans)
    explanation_index = _index_by_id(anomaly_explanations)
    report_used: Dict[str, int] = {}
    plan_used: Dict[str, int] = {}
    explanation_used: Dict[str, int] = {}

    for item in payloads:
        if isinstance(item, dict):
            payload_copy = dict(item)
        else:
            payload_copy = item

        if not isinstance(item, dict):
            result["rejected"].append(payload_copy)
            continue

        payload_id = item.get("id")
        report = _take_report(report_index, report_used, payload_id)
        plan = _take_report(plan_index, plan_used, payload_id)
        explanation = _take_report(explanation_index, explanation_used, payload_id)

        contract_valid = report.get("valid") is True
        repairable = report.get("repairable") is True
        repair_needed = plan.get("needed") is True
        replayable = plan.get("replayable") is True
        repaired_payload = plan.get("repaired_payload")
        action = explanation.get("action")

        if action == "reject" or (not contract_valid and not repairable):
            result["rejected"].append(payload_copy)
            continue

        if action in ("pending_upstream", "await_upstream", "request_upstream", "upstream_fill"):
            result["pending_upstream"].append(payload_copy)
            continue

        if repair_needed:
            if not replayable or not isinstance(repaired_payload, dict):
                if action == "reject" or not repairable:
                    result["rejected"].append(payload_copy)
                else:
                    result["pending_upstream"].append(payload_copy)
                continue

            candidate = dict(repaired_payload)
            if _is_successful_history_match(replay_history, payload_id, item, candidate):
                result["dedup_skipped"].append(payload_copy)
            else:
                result["replay"].append(candidate)
            continue

        if contract_valid and (action in (None, "process")):
            if _is_successful_history_match(replay_history, payload_id, item, item):
                result["dedup_skipped"].append(payload_copy)
            else:
                result["process"].append(payload_copy)
            continue

        if action == "replay_repaired" and isinstance(repaired_payload, dict) and replayable:
            candidate = dict(repaired_payload)
            if _is_successful_history_match(replay_history, payload_id, item, candidate):
                result["dedup_skipped"].append(payload_copy)
            else:
                result["replay"].append(candidate)
            continue

        if not contract_valid:
            result["rejected"].append(payload_copy)
        else:
            result["process"].append(payload_copy)

    return result
