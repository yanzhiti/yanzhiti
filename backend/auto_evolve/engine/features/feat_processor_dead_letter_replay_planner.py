from typing import Any, Dict, List, Optional

NAME = "processor_dead_letter_replay_planner"
CAPABILITY = "为 core/processor.py 在重放准入、批次隔离与补偿检查点结果之后生成确定性的死信登记、最小复核问题与受控重放恢复计划，区分可自动恢复、需上游补齐与永久拒收的失败记录并抑制无新证据的重复重放。"
CONSUMER = "core/processor.py"

_PERMANENT_REASONS = {
    "permanent",
    "unprocessable",
    "unrecoverable",
    "non_replayable",
    "non_replayable_side_effect",
    "inconsistent",
    "compensation_failed",
    "compensation_inconsistent",
    "permanent_reject",
}

_PERMANENT_STATUSES = {
    "permanent",
    "unprocessable",
    "unrecoverable",
    "non_replayable",
    "inconsistent",
    "failed",
    "rejected",
    "quarantined",
    "isolated",
}

_MISSING_UPSTREAM_QUESTION = "provide_missing_upstream_evidence"
_DEFAULT_PRECONDITION = "upstream_evidence_present"


def _as_list(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _record_id(item: Any) -> Optional[str]:
    if isinstance(item, dict):
        rid = item.get("record_id")
        if rid is None:
            rid = item.get("id")
        if rid is not None:
            return str(rid)
    return None


def _index_by_record(value: Any) -> Dict[str, List[Dict[str, Any]]]:
    indexed: Dict[str, List[Dict[str, Any]]] = {}
    if isinstance(value, dict):
        for key, val in value.items():
            rid = str(key)
            if isinstance(val, dict):
                entry = dict(val)
                entry.setdefault("record_id", rid)
            else:
                entry = {"record_id": rid, "value": val}
            indexed.setdefault(rid, []).append(entry)
        return indexed

    for item in _as_list(value):
        rid = _record_id(item)
        if rid is None:
            continue
        entry = dict(item) if isinstance(item, dict) else {"value": item}
        entry["record_id"] = rid
        indexed.setdefault(rid, []).append(entry)
    return indexed


def _is_permanent_entry(entry: Dict[str, Any]) -> bool:
    reason = entry.get("reason")
    if isinstance(reason, str) and reason in _PERMANENT_REASONS:
        return True
    if entry.get("permanent") is True or entry.get("recoverable") is False:
        return True
    if entry.get("replayable") is False or entry.get("unrecoverable") is True:
        return True
    if entry.get("consistent") is False:
        return True

    status = entry.get("status")
    if isinstance(status, str):
        normalized = status.lower()
        if normalized in _PERMANENT_STATUSES:
            return True
        if "inconsistent" in normalized or "unrecoverable" in normalized:
            return True
        if "permanent" in normalized or "unprocessable" in normalized:
            return True
    return False


def _permanent_reason(entries: List[Dict[str, Any]], fallback: str) -> str:
    for entry in entries:
        reason = entry.get("reason")
        if isinstance(reason, str) and reason in _PERMANENT_REASONS:
            return reason
    for entry in entries:
        status = entry.get("status")
        if isinstance(status, str) and status.lower() in {
            "inconsistent",
            "unrecoverable",
            "unprocessable",
            "permanent",
        }:
            return status.lower()
    for entry in entries:
        reason = entry.get("reason")
        if isinstance(reason, str) and reason:
            return reason
    for entry in entries:
        status = entry.get("status")
        if isinstance(status, str) and status:
            return status
    return fallback


def _is_missing_upstream(entry: Dict[str, Any]) -> bool:
    if entry.get("status") != "rejected":
        return False
    reason = entry.get("reason")
    return reason in {"missing_upstream", "missing_upstream_evidence"}


def _has_new_evidence(
    rid: str,
    history_map: Dict[str, List[Dict[str, Any]]],
    admission_entries: List[Dict[str, Any]],
) -> bool:
    for entry in history_map.get(rid, []):
        if entry.get("new_evidence") is True:
            return True
        evidence = entry.get("evidence")
        if isinstance(evidence, dict) and evidence.get("new_evidence") is True:
            return True
    for entry in admission_entries:
        if entry.get("new_evidence") is True:
            return True
        if entry.get("upstream_evidence_present") is True:
            return True
        if entry.get("evidence_provided") is True:
            return True
    return False


def _attempts_for(
    rid: str, history_map: Dict[str, List[Dict[str, Any]]]
) -> int:
    attempts = 0
    for entry in history_map.get(rid, []):
        raw = entry.get("attempts", 0)
        if isinstance(raw, bool):
            value = int(raw)
        elif isinstance(raw, (int, float)):
            value = int(raw)
        else:
            try:
                value = int(str(raw))
            except (TypeError, ValueError):
                value = 0
        if value > attempts:
            attempts = value
    return attempts


def _max_attempts(policy: Dict[str, Any]) -> Optional[int]:
    raw = policy.get("max_attempts")
    if raw is None:
        return None
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, float)):
        return int(raw)
    try:
        return int(str(raw))
    except (TypeError, ValueError):
        return None


def _preconditions_for(
    rid: str,
    history_map: Dict[str, List[Dict[str, Any]]],
    admission_entries: List[Dict[str, Any]],
) -> List[str]:
    conditions = set()
    for entry in history_map.get(rid, []):
        raw = entry.get("preconditions")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item:
                    conditions.add(item)
        elif isinstance(raw, str) and raw:
            conditions.add(raw)

    for entry in admission_entries:
        raw = entry.get("preconditions")
        if isinstance(raw, list):
            for item in raw:
                if isinstance(item, str) and item:
                    conditions.add(item)

    if not conditions:
        conditions.add(_DEFAULT_PRECONDITION)
    return sorted(conditions)


def run(
    admission_results: list,
    quarantine_plan: dict,
    compensation_plan: dict,
    checkpoint_plan: dict,
    replay_history: list,
    recovery_policy: dict | None = None,
) -> dict:
    policy = _as_dict(recovery_policy)
    max_attempts = _max_attempts(policy)

    admission_map = _index_by_record(admission_results)
    quarantine_map = _index_by_record(quarantine_plan)
    compensation_map = _index_by_record(compensation_plan)
    checkpoint_map = _index_by_record(checkpoint_plan)
    history_map = _index_by_record(replay_history)

    candidate_ids = set()
    for mapping in (
        admission_map,
        quarantine_map,
        compensation_map,
        checkpoint_map,
        history_map,
    ):
        candidate_ids.update(mapping.keys())

    replay_candidates: List[str] = []
    dead_letter_map: Dict[str, Dict[str, Any]] = {}
    suppressed_set = set()

    for rid in sorted(candidate_ids):
        admissions = admission_map.get(rid, [])
        quarantines = quarantine_map.get(rid, [])
        compensations = compensation_map.get(rid, [])
        checkpoints = checkpoint_map.get(rid, [])
        histories = history_map.get(rid, [])

        has_new_evidence = _has_new_evidence(rid, history_map, admissions)
        attempts = _attempts_for(rid, history_map)
        over_limit = (
            max_attempts is not None
            and attempts >= max_attempts
            and not has_new_evidence
        )

        # 1. Permanent failure from quarantine / compensation / admission.
        perm_sources: List[Dict[str, Any]] = []
        for entry in quarantines + compensations:
            if _is_permanent_entry(entry):
                perm_sources.append(entry)
        for entry in admissions:
            reason = entry.get("reason")
            if entry.get("status") == "rejected" and reason in _PERMANENT_REASONS:
                perm_sources.append(entry)
            elif _is_permanent_entry(entry) and entry.get("status") != "admitted":
                if entry.get("status") in {"permanent", "unprocessable", "unrecoverable"}:
                    perm_sources.append(entry)

        if perm_sources:
            reason = _permanent_reason(perm_sources, "permanent")
            dead_letter_map[rid] = {
                "record_id": rid,
                "disposition": "permanent_reject",
                "reason": reason,
                "questions": [],
            }
            continue

        # 2. Missing upstream evidence: replay only with new evidence, otherwise dead-letter.
        missing_upstream = any(_is_missing_upstream(e) for e in admissions)
        if missing_upstream:
            if has_new_evidence and not over_limit:
                replay_candidates.append(rid)
            elif over_limit and not missing_upstream:
                suppressed_set.add(rid)
            else:
                dead_letter_map[rid] = {
                    "record_id": rid,
                    "disposition": "awaiting_evidence",
                    "reason": "missing_upstream",
                    "questions": [_MISSING_UPSTREAM_QUESTION],
                }
            continue

        # 3. Other ordinary rejections from admission go to dead_letter (or suppressed if capped).
        rejected_entries = [
            e for e in admissions if e.get("status") == "rejected"
        ]
        if rejected_entries:
            if over_limit:
                suppressed_set.add(rid)
            else:
                reason = _permanent_reason(rejected_entries, "rejected")
                questions: List[str] = []
                if reason in {"missing_field", "missing_required_field"}:
                    questions = [_MISSING_UPSTREAM_QUESTION]
                dead_letter_map[rid] = {
                    "record_id": rid,
                    "disposition": "awaiting_evidence",
                    "reason": reason,
                    "questions": questions,
                }
            continue

        # 4. Quarantined records that are not permanently failed.
        if quarantines:
            if over_limit:
                suppressed_set.add(rid)
            else:
                reason = _permanent_reason(quarantines, "quarantined")
                dead_letter_map[rid] = {
                    "record_id": rid,
                    "disposition": "awaiting_evidence",
                    "reason": reason,
                    "questions": [_MISSING_UPSTREAM_QUESTION],
                }
            continue

        # 5. Compensation entries that are not consistent/committed and not already handled.
        non_clean_comp = []
        for entry in compensations:
            status = entry.get("status")
            if status not in {"consistent", "committed", "compensated", "ok", None}:
                non_clean_comp.append(entry)
        if non_clean_comp:
            if over_limit:
                suppressed_set.add(rid)
            else:
                reason = _permanent_reason(non_clean_comp, "compensation_required")
                dead_letter_map[rid] = {
                    "record_id": rid,
                    "disposition": "awaiting_evidence",
                    "reason": reason,
                    "questions": [],
                }
            continue

        # 6. Controlled replay eligibility: must have a failure/quarantine context or
        #    explicit new evidence, never merely a committed checkpoint or bare history.
        admitted = any(e.get("status") == "admitted" for e in admissions)
        has_failure_context = bool(admissions or quarantines or compensations)
        explicit_replay = any(
            e.get("replay") is True or e.get("eligible") is True for e in histories
        )

        should_consider_replay = False
        if admitted and (has_new_evidence or explicit_replay):
            should_consider_replay = True
        elif has_failure_context and (has_new_evidence or explicit_replay):
            should_consider_replay = True

        if should_consider_replay:
            if over_limit:
                suppressed_set.add(rid)
            else:
                replay_candidates.append(rid)
        elif over_limit and has_failure_context:
            suppressed_set.add(rid)

    replay_ids = sorted(set(replay_candidates))
    replay = []
    for order, rid in enumerate(replay_ids):
        replay.append(
            {
                "record_id": rid,
                "preconditions": _preconditions_for(rid, history_map, admission_map.get(rid, [])),
                "order": order,
            }
        )

    dead_letter = [dead_letter_map[rid] for rid in sorted(dead_letter_map.keys())]
    suppressed = sorted(suppressed_set)

    return {
        "replay": replay,
        "dead_letter": dead_letter,
        "suppressed": suppressed,
    }
