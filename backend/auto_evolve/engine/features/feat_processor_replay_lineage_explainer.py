NAME = "processor_replay_lineage_explainer"
CAPABILITY = "为 core/processor.py 汇总契约诊断、最小修复、重放准入、批次隔离与补偿检查点结果之间的字段级证据链，输出确定性的处理谱系摘要、未决前置条件与最小复核问题集，避免多阶段重放裁定互相矛盾或无法向调用方解释。"
CONSUMER = "core/processor.py"


def _as_list(value):
    return value if isinstance(value, list) else []


def _index_by_id(items):
    indexed = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        item_id = item.get("id")
        if not isinstance(item_id, str):
            continue
        indexed.setdefault(item_id, []).append(item)
    return indexed


def _field_names(item):
    fields = item.get("fields", [])
    if not isinstance(fields, list):
        return set()
    return {field for field in fields if isinstance(field, str)}


def _is_quarantined(item):
    return item.get("quarantine") is True


def _has_conflict(entries):
    if len(entries) <= 1:
        return False
    admit_values = {entry.get("admit") for entry in entries if "admit" in entry}
    quarantine_values = {
        entry.get("quarantine")
        for entry in entries
        if "quarantine" in entry
    }
    return len(admit_values) > 1 or len(quarantine_values) > 1


def run(
    records: list[dict],
    contract_reports: list[dict],
    repair_plans: list[dict],
    admission_decisions: list[dict],
    quarantine_plans: list[dict],
    compensation_plans: list[dict] | None = None,
    checkpoint_plans: list[dict] | None = None,
) -> dict:
    contract_by_id = _index_by_id(_as_list(contract_reports))
    repair_by_id = _index_by_id(_as_list(repair_plans))
    admission_by_id = _index_by_id(_as_list(admission_decisions))
    quarantine_by_id = _index_by_id(_as_list(quarantine_plans))
    compensation_by_id = _index_by_id(_as_list(compensation_plans))
    checkpoint_by_id = _index_by_id(_as_list(checkpoint_plans))

    record_ids = set()
    for record in _as_list(records):
        if isinstance(record, dict) and isinstance(record.get("id"), str):
            record_ids.add(record["id"])

    all_ids = sorted(
        record_ids
        | set(contract_by_id)
        | set(repair_by_id)
        | set(admission_by_id)
        | set(quarantine_by_id)
        | set(compensation_by_id)
        | set(checkpoint_by_id)
    )

    summaries = []
    review = set()

    for record_id in all_ids:
        admissions = admission_by_id.get(record_id, [])
        quarantines = quarantine_by_id.get(record_id, [])
        repairs = repair_by_id.get(record_id, [])
        contracts = contract_by_id.get(record_id, [])
        compensations = compensation_by_id.get(record_id, [])
        checkpoints = checkpoint_by_id.get(record_id, [])

        quarantine_flag = any(_is_quarantined(item) for item in quarantines)
        admit_flag = any(item.get("admit") is True for item in admissions)

        conflict = (
            _has_conflict(admissions)
            or _has_conflict(quarantines)
            or (admit_flag and quarantine_flag)
        )

        affected_fields = set()
        for item in contracts + repairs:
            affected_fields.update(_field_names(item))

        if conflict:
            status = "review"
            fields = sorted(affected_fields)
            review.add(record_id)
        elif quarantine_flag:
            status = "quarantine"
            fields = []
        elif admit_flag:
            status = "direct"
            fields = sorted(affected_fields)
        else:
            status = "blocked"
            fields = sorted(affected_fields)

        summaries.append(
            {
                "id": record_id,
                "status": status,
                "fields": fields,
            }
        )

    return {
        "records": summaries,
        "review": sorted(review),
    }
