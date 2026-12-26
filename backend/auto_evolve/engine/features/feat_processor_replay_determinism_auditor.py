NAME = "processor_replay_determinism_auditor"
CAPABILITY = "为 core/processor.py 的重放准入与批次隔离结果提供确定性审计，核对同一载荷在原始与修复后重放路径上的规范化结果、字段影响范围与准入裁定是否一致，并输出可解释的放行、重放或隔离复核决策。"
CONSUMER = "core/processor.py"


def _canonical(value):
    if isinstance(value, dict):
        return tuple(
            (key, _canonical(value[key]))
            for key in sorted(value.keys(), key=lambda item: str(item))
        )
    if isinstance(value, (list, tuple)):
        return tuple(_canonical(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted((_canonical(item) for item in value), key=repr))
    return value


def _as_mapping(value):
    return value if isinstance(value, dict) else {}


def _as_list(value):
    if isinstance(value, (list, tuple)):
        return list(value)
    return []


def _field_map(payload):
    if not isinstance(payload, dict):
        return {}
    return dict(payload)


def _changed_outside_scope(original, repaired, declared):
    declared_set = set(declared)
    original_map = _field_map(original)
    repaired_map = _field_map(repaired)
    keys = set(original_map.keys()) | set(repaired_map.keys())
    outside = set()
    for key in keys:
        if key in declared_set:
            continue
        if key not in original_map or key not in repaired_map:
            outside.add(key)
            continue
        if _canonical(original_map[key]) != _canonical(repaired_map[key]):
            outside.add(key)
    return sorted(outside, key=lambda item: str(item))


def _decision_rank(value):
    text = str(value or "").strip().lower()
    if text in ("reject", "quarantine", "isolate", "deny", "block"):
        return "reject"
    if text in ("review", "manual_review", "recheck", "hold"):
        return "review"
    if text in ("replay", "replay_after_repair", "repair_then_replay", "retry"):
        return "replay"
    return "allow"


def run(payload: dict, contract_report: dict, repair_plan: dict, anomaly_report: dict, admission_plan: dict, batch_plan: dict | None = None) -> dict:
    payload_map = _as_mapping(payload)
    contract = _as_mapping(contract_report)
    repair = _as_mapping(repair_plan)
    anomaly = _as_mapping(anomaly_report)
    admission = _as_mapping(admission_plan)
    batch = _as_mapping(batch_plan) if batch_plan is not None else {}

    original_payload = payload_map.get("payload", payload_map)
    if not isinstance(original_payload, dict):
        original_payload = {}

    repaired_payload = repair.get("repaired_payload", original_payload)
    if not isinstance(repaired_payload, dict):
        repaired_payload = {}

    declared_changed = _as_list(repair.get("changed_fields", []))
    reasons = []

    outside_changes = _changed_outside_scope(original_payload, repaired_payload, declared_changed)
    if outside_changes:
        reasons.append("repair_scope_mismatch")

    declared_set = set(declared_changed)
    for field in declared_changed:
        if field in original_payload and field in repaired_payload:
            if _canonical(original_payload[field]) == _canonical(repaired_payload[field]):
                if "repair_declared_change_missing" not in reasons:
                    reasons.append("repair_declared_change_missing")
                break
    for key in set(original_payload.keys()) ^ set(repaired_payload.keys()):
        if key not in declared_set and "repair_scope_mismatch" not in reasons:
            reasons.append("repair_scope_mismatch")
            break

    requires_reject = bool(anomaly.get("requires_reject", False))
    admission_decision = _decision_rank(admission.get("decision", "allow"))
    anomaly_decision = _decision_rank(anomaly.get("decision", anomaly.get("admission", "")))

    if requires_reject and admission_decision in ("allow", "replay"):
        reasons.append("admission_reject_conflict")
    if anomaly_decision == "reject" and admission_decision in ("allow", "replay"):
        if "admission_reject_conflict" not in reasons:
            reasons.append("admission_reject_conflict")

    contract_valid = contract.get("valid", True)
    if contract_valid is False and admission_decision == "allow" and not declared_changed:
        if repair.get("repaired_payload") is None or _canonical(repaired_payload) == _canonical(original_payload):
            if anomaly_decision == "reject" or requires_reject:
                if "admission_reject_conflict" not in reasons:
                    reasons.append("admission_reject_conflict")

    dependencies = []
    for source in (batch, admission, payload_map):
        for key in ("replay_dependencies", "dependencies", "depends_on"):
            if key in source and source[key] is not None:
                raw = source[key]
                if isinstance(raw, dict):
                    for item_key in sorted(raw.keys(), key=lambda item: str(item)):
                        deps = _as_list(raw[item_key])
                        dependencies.append((item_key, deps))
                elif isinstance(raw, (list, tuple)):
                    for entry in raw:
                        if isinstance(entry, dict):
                            item_key = entry.get("id", entry.get("record_id", entry.get("item")))
                            deps = entry.get("depends_on", entry.get("dependencies", []))
                            dependencies.append((item_key, _as_list(deps)))
                break
        if dependencies:
            break

    local_order = []
    for source in (batch, admission):
        for key in ("local_allow_order", "replay_order", "processing_order", "order", "allowed_order"):
            if key in source and isinstance(source[key], (list, tuple)):
                local_order = list(source[key])
                break
        if local_order:
            break

    if local_order and dependencies:
        position = {}
        for index, item in enumerate(local_order):
            item_id = item.get("id", item.get("record_id")) if isinstance(item, dict) else item
            if item_id not in position:
                position[item_id] = index
        dependency_violation = False
        for item_id, deps in dependencies:
            if item_id not in position:
                continue
            for dep in deps:
                dep_id = dep.get("id", dep.get("record_id")) if isinstance(dep, dict) else dep
                if dep_id in position and position[dep_id] > position[item_id]:
                    dependency_violation = True
                    break
            if dependency_violation:
                break
        if dependency_violation:
            reasons.append("replay_dependency_order_violation")

    normalized_reasons = []
    for reason in reasons:
        if reason not in normalized_reasons:
            normalized_reasons.append(reason)

    if "repair_scope_mismatch" in normalized_reasons or "admission_reject_conflict" in normalized_reasons or "replay_dependency_order_violation" in normalized_reasons:
        decision = "review"
        if requires_reject and admission_decision == "allow":
            decision = "quarantine"
        if "replay_dependency_order_violation" in normalized_reasons and "repair_scope_mismatch" not in normalized_reasons and "admission_reject_conflict" not in normalized_reasons:
            decision = "review"
    elif admission_decision == "reject" or requires_reject:
        decision = "quarantine"
    elif admission_decision == "review":
        decision = "review"
    elif admission_decision == "replay" or (declared_changed and repaired_payload != original_payload):
        decision = "replay"
    else:
        decision = "allow"

    if decision == "allow":
        normalized_reasons = []

    return {
        "decision": decision,
        "reasons": normalized_reasons,
    }
