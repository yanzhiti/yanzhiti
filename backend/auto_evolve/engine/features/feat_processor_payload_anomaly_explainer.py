import math
from typing import Any, Dict, List, Optional, Set

NAME = "processor_payload_anomaly_explainer"
CAPABILITY = "为 core/processor.py 在载荷契约诊断与修复计划之后生成确定性的异常归因、字段级影响范围与下游处理准入解释，区分可继续处理、需修复后重放和必须拒绝的输入并给出可审计理由。"
CONSUMER = "core/processor.py"

_REQUIRED_FIELDS = ("id", "amount", "meta")


def _is_non_finite(value: Any) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def _contains_non_finite(value: Any, seen: Optional[Set[int]] = None) -> bool:
    if _is_non_finite(value):
        return True
    if isinstance(value, (dict, list, tuple)):
        if seen is None:
            seen = set()
        marker = id(value)
        if marker in seen:
            return False
        seen.add(marker)
        if isinstance(value, dict):
            items = list(value.values())
        else:
            items = list(value)
        return any(_contains_non_finite(item, seen) for item in items)
    return False


def _is_valid_amount(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return True


def _local_field_issues(payload: Dict[str, Any]) -> Dict[str, List[str]]:
    issues: Dict[str, List[str]] = {}
    for field in _REQUIRED_FIELDS:
        if field not in payload:
            issues.setdefault(field, []).append("missing_required_field")

    if "id" in payload:
        value = payload["id"]
        if not isinstance(value, str) or not value.strip():
            issues.setdefault("id", []).append("invalid_id_type")

    if "amount" in payload:
        value = payload["amount"]
        if _is_non_finite(value):
            issues.setdefault("amount", []).append("non_finite_number")
        elif not _is_valid_amount(value):
            issues.setdefault("amount", []).append("invalid_amount_type")

    if "meta" in payload:
        value = payload["meta"]
        if not isinstance(value, dict):
            issues.setdefault("meta", []).append("invalid_meta_structure")
        elif _contains_non_finite(value):
            issues.setdefault("meta", []).append("non_finite_number")

    for key in sorted(payload.keys(), key=lambda item: str(item)):
        if _contains_non_finite(payload[key]) and key not in issues:
            issues.setdefault(str(key), []).append("non_finite_number")
    return issues


def _collect_entries(source: Any) -> List[Dict[str, Any]]:
    if source is None:
        return []
    if isinstance(source, dict):
        for key in ("issues", "violations", "errors", "findings", "diagnostics", "anomalies", "fields"):
            value = source.get(key)
            if isinstance(value, list):
                result: List[Dict[str, Any]] = []
                for item in value:
                    if isinstance(item, dict):
                        result.append(item)
                    elif isinstance(item, str):
                        result.append({"field": item, "reason": item})
                if result:
                    return result
            elif isinstance(value, dict):
                result = []
                for field_name in sorted(value.keys(), key=lambda item: str(item)):
                    detail = value[field_name]
                    if isinstance(detail, dict):
                        entry = dict(detail)
                        entry.setdefault("field", field_name)
                    elif isinstance(detail, list):
                        for sub in detail:
                            if isinstance(sub, dict):
                                entry = dict(sub)
                                entry.setdefault("field", field_name)
                                result.append(entry)
                            else:
                                result.append({"field": field_name, "reason": str(sub)})
                        continue
                    else:
                        entry = {"field": field_name, "reason": str(detail)}
                    result.append(entry)
                if result:
                    return result
        if "field" in source or "path" in source or "field_path" in source:
            return [source]
        return []
    if isinstance(source, list):
        result = []
        for item in source:
            if isinstance(item, dict):
                result.append(item)
            elif isinstance(item, str):
                result.append({"field": item, "reason": item})
        return result
    return []


def _entry_field(entry: Dict[str, Any]) -> Optional[str]:
    for key in ("field", "path", "field_path", "key", "name"):
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _entry_text(entry: Dict[str, Any]) -> str:
    parts: List[str] = []
    for key in (
        "reason", "code", "type", "kind", "issue", "category", "severity",
        "action", "repair_action", "status", "classification", "decision",
        "message", "strategy", "resolution",
    ):
        value = entry.get(key)
        if isinstance(value, str):
            parts.append(value.lower())
    return " ".join(parts)


def _is_repairable_entry(entry: Dict[str, Any]) -> bool:
    text = _entry_text(entry)
    for flag in ("repairable", "auto_repairable", "can_repair", "fixable", "auto_fixable"):
        if entry.get(flag) is True:
            return True
        if entry.get(flag) is False:
            return False
    negative_markers = (
        "unrepairable", "non_repairable", "not_repairable", "irreparable",
        "cannot_repair", "can_not_repair", "must_reject", "reject", "manual",
        "upstream", "unfixable", "not_fixable",
    )
    if any(marker in text for marker in negative_markers):
        return False
    positive_markers = (
        "auto_repair", "autorepair", "repairable", "auto_fix", "coerce",
        "normalize", "default", "sanitize", "convert", "cast", "fill",
        "strip", "clamp", "drop", "replace", "repair",
    )
    return any(marker in text for marker in positive_markers)


def _is_blocking_entry(entry: Dict[str, Any]) -> bool:
    text = _entry_text(entry)
    for flag in ("must_reject", "blocking", "fatal", "reject"):
        if entry.get(flag) is True:
            return True
    severity = entry.get("severity")
    if isinstance(severity, str) and severity.lower() in ("critical", "fatal", "error", "high"):
        return True
    markers = (
        "missing_required", "missing_field", "required_missing", "unrepairable",
        "non_repairable", "irreparable", "must_reject", "reject", "fatal",
        "invalid_amount_type", "invalid_id_type", "invalid_meta_structure",
        "type_violation", "schema_violation", "non_finite",
    )
    return any(marker in text for marker in markers)


def _plan_actions(repair_plan: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    actions: Dict[str, Dict[str, Any]] = {}
    if not isinstance(repair_plan, dict):
        return actions

    for key in ("actions", "steps", "repairs", "operations", "fixes", "plan"):
        value = repair_plan.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    field = _entry_field(item)
                    if field:
                        actions[field] = item
        elif isinstance(value, dict):
            for field in sorted(value.keys(), key=lambda item: str(item)):
                detail = value[field]
                if isinstance(detail, dict):
                    entry = dict(detail)
                    entry.setdefault("field", field)
                else:
                    entry = {"field": field, "action": str(detail)}
                actions[str(field)] = entry

    for key in ("auto_repairable", "auto_fixable", "repairable_fields", "auto_repairs"):
        value = repair_plan.get(key)
        if isinstance(value, list):
            for field in value:
                if isinstance(field, str):
                    actions.setdefault(field, {"field": field, "action": "auto_repair"})
        elif isinstance(value, dict):
            for field in sorted(value.keys(), key=lambda item: str(item)):
                actions.setdefault(str(field), {"field": str(field), "action": "auto_repair"})

    for key in ("unrepairable", "unrepairable_fields", "reject_fields", "must_reject_fields", "manual_fields", "upstream_fields"):
        value = repair_plan.get(key)
        if isinstance(value, list):
            for field in value:
                if isinstance(field, str):
                    actions[field] = {"field": field, "action": "reject", "repairable": False}

    for field in _REQUIRED_FIELDS:
        if field in repair_plan and isinstance(repair_plan[field], (dict, str)):
            detail = repair_plan[field]
            if isinstance(detail, dict):
                entry = dict(detail)
                entry.setdefault("field", field)
            else:
                entry = {"field": field, "action": detail}
            actions.setdefault(field, entry)

    return actions


def _action_is_repair(entry: Optional[Dict[str, Any]]) -> bool:
    if entry is None:
        return False
    if entry.get("repairable") is False or entry.get("auto_repairable") is False:
        return False
    if entry.get("repairable") is True or entry.get("auto_repairable") is True:
        return True
    text = _entry_text(entry)
    if any(marker in text for marker in ("reject", "unrepairable", "manual", "upstream", "skip", "none")):
        return False
    return any(
        marker in text
        for marker in ("auto", "repair", "fix", "coerce", "normalize", "default", "convert", "sanitize", "fill", "replace", "drop", "cast")
    )


def run(payload: dict, contract_report: dict | None = None, repair_plan: dict | None = None) -> dict:
    safe_payload: Dict[str, Any] = payload if isinstance(payload, dict) else {}
    local_issues = _local_field_issues(safe_payload)

    report_entries = _collect_entries(contract_report)
    plan_actions = _plan_actions(repair_plan)

    report_by_field: Dict[str, List[Dict[str, Any]]] = {}
    for entry in report_entries:
        field = _entry_field(entry)
        if field:
            report_by_field.setdefault(field, []).append(entry)

    candidate_fields: Set[str] = set(local_issues.keys()) | set(report_by_field.keys()) | set(plan_actions.keys())

    must_reject_fields: Set[str] = set()
    replay_fields: Set[str] = set()
    affected_fields: Set[str] = set()

    for field in sorted(candidate_fields):
        entries = report_by_field.get(field, [])
        action = plan_actions.get(field)
        local = local_issues.get(field, [])

        field_must_reject = False
        field_repairable = False

        if action is not None:
            action_text = _entry_text(action)
            if any(marker in action_text for marker in ("reject", "unrepairable", "non_repairable")) or action.get("repairable") is False:
                field_must_reject = True
            elif _action_is_repair(action):
                field_repairable = True

        for entry in entries:
            if not _is_blocking_entry(entry) and not _entry_text(entry):
                continue
            if _is_repairable_entry(entry):
                field_repairable = True
            elif _is_blocking_entry(entry):
                field_must_reject = True

        if local and not entries and action is None:
            # Without external diagnosis/plan, distinguish intrinsically unrecoverable
            # type violations from potentially normalizable numeric anomalies.
            if any(issue in ("invalid_amount_type", "invalid_id_type", "invalid_meta_structure") for issue in local):
                field_must_reject = True
            elif any(issue in ("missing_required_field",) for issue in local):
                field_must_reject = True

        if field_must_reject and not field_repairable:
            must_reject_fields.add(field)
            affected_fields.add(field)
        elif field_repairable:
            replay_fields.add(field)
            affected_fields.add(field)
        elif local or entries:
            # Non-blocking informational findings do not prevent direct processing
            # unless they represent an unresolved contract violation.
            blocking = any(_is_blocking_entry(entry) for entry in entries)
            if blocking or local:
                must_reject_fields.add(field)
                affected_fields.add(field)

    if isinstance(repair_plan, dict):
        plan_decision = repair_plan.get("decision")
        if isinstance(plan_decision, str) and plan_decision.lower() in ("reject", "must_reject") and not replay_fields and not affected_fields:
            # Explicit plan-level rejection only forces rejection when there are
            # unresolved issues or the payload itself is invalid.
            if local_issues or report_entries:
                for field in local_issues:
                    must_reject_fields.add(field)
                    affected_fields.add(field)

    if must_reject_fields:
        decision = "reject"
        processable = False
        replay_required = False
        must_reject = True
        fields = sorted(must_reject_fields)
        reasons = ["unrepairable_contract_violation"]
    elif replay_fields:
        decision = "replay"
        processable = False
        replay_required = True
        must_reject = False
        fields = sorted(replay_fields)
        reasons = ["repairable_contract_violation"]
    else:
        decision = "allow"
        processable = True
        replay_required = False
        must_reject = False
        fields = []
        reasons = []

    return {
        "decision": decision,
        "processable": processable,
        "replay_required": replay_required,
        "must_reject": must_reject,
        "fields": fields,
        "reasons": reasons,
    }
