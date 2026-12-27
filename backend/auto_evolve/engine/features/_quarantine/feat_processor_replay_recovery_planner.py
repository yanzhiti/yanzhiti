NAME = "processor_replay_recovery_planner"
CAPABILITY = "为 core/processor.py 在重放准入、批次隔离、补偿与检查点结果之上生成确定性的最小恢复编排计划，按业务实体聚合未决前置条件与副作用风险，输出可立即重放、需先补齐上游输入、需人工复核与永久终止的记录分组及恢复顺序，避免多阶段裁定各自为政导致重复重放或恢复死循环。"
CONSUMER = "core/processor.py"


def _index_by_id(items):
    indexed = {}
    for item in items or []:
        if isinstance(item, dict) and "id" in item:
            indexed[item["id"]] = item
    return indexed


def _has_new_evidence(record, admission):
    for source in (record, admission):
        if not isinstance(source, dict):
            continue
        if source.get("new_evidence") is True or source.get("has_new_evidence") is True:
            return True
        evidence = source.get("evidence")
        if isinstance(evidence, dict) and evidence.get("new") is True:
            return True
    return False


def _repeated_failure_without_evidence(record, admission):
    for source in (record, admission):
        if not isinstance(source, dict):
            continue
        if source.get("repeat_failure") is True or source.get("repeated_failure") is True:
            if not _has_new_evidence(record, admission):
                return True
        attempts = source.get("failed_attempts", source.get("retry_count"))
        if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts >= 2:
            if not _has_new_evidence(record, admission):
                return True
    return False


def run(records: list[dict], admission_results: list[dict], quarantine_results: list[dict], compensation_results: list[dict], checkpoint_results: list[dict], max_batch_size: int = 50) -> dict:
    result = {
        "immediate_replay": [],
        "upstream_input_required": [],
        "manual_review": [],
        "permanent_termination": [],
    }
    if not records:
        return result

    admissions = _index_by_id(admission_results)
    quarantines = _index_by_id(quarantine_results)
    compensations = _index_by_id(compensation_results)
    checkpoints = _index_by_id(checkpoint_results)

    try:
        batch_limit = int(max_batch_size)
    except (TypeError, ValueError):
        batch_limit = 50
    if batch_limit <= 0:
        batch_limit = 1

    immediate_candidates = []
    for position, record in enumerate(records):
        if not isinstance(record, dict) or "id" not in record:
            continue
        record_id = record["id"]
        admission = admissions.get(record_id, {})
        quarantine = quarantines.get(record_id, {})
        compensation = compensations.get(record_id, {})
        checkpoint = checkpoints.get(record_id, {})

        admitted = admission.get("admitted", record.get("admitted", False)) is True
        quarantined = quarantine.get("quarantined", record.get("quarantined", False)) is True

        if not admitted or quarantined:
            result["upstream_input_required"].append(record_id)
            continue

        compensable = compensation.get("compensable", record.get("compensable", True)) is not False
        if not compensable:
            result["manual_review"].append(record_id)
            continue

        resume = checkpoint.get("resume", record.get("resume", False)) is True
        if not resume or _repeated_failure_without_evidence(record, admission):
            result["manual_review"].append(record_id)
            continue

        layer = checkpoint.get("causality_layer", record.get("causality_layer", 0))
        if not isinstance(layer, (int, float)) or isinstance(layer, bool):
            layer = 0
        immediate_candidates.append((layer, position, record_id))

    immediate_candidates.sort(key=lambda item: (item[0], item[1]))

    # Each causality layer is an independent recovery barrier: records in a later
    # layer must not share a batch with records that must complete beforehand.
    current_layer = None
    current_batch = []
    for layer, _position, record_id in immediate_candidates:
        if current_layer is None or layer != current_layer or len(current_batch) >= batch_limit:
            if current_batch:
                result["immediate_replay"].append(current_batch)
            current_batch = []
            current_layer = layer
        current_batch.append(record_id)
    if current_batch:
        result["immediate_replay"].append(current_batch)

    return result
