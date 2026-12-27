NAME = "processor_replay_checkpoint_planner"
CAPABILITY = "为 core/processor.py 的重放准入、批次隔离与补偿结果生成纯函数式检查点切分与断点续放计划，按字段依赖和外部效果边界识别可安全落检查点的位置，输出确定性检查点序列、续放起点与不可续放隔离项。"
CONSUMER = "core/processor.py 的重放执行与批次恢复入口（后续接线任务在重放准入与补偿裁定之后调用，用于决定断点续放或整体重放）"


def _as_list(value):
    return list(value) if isinstance(value, (list, tuple)) else []


def _as_dict(value):
    return dict(value) if isinstance(value, dict) else {}


def _record_id(item, index):
    if isinstance(item, dict):
        for key in ("record_id", "id", "key"):
            if item.get(key) is not None:
                return str(item[key])
    return "record_%d" % index


def _deps(item):
    if not isinstance(item, dict):
        return []
    raw = item.get("depends_on", item.get("dependencies", []))
    if isinstance(raw, str):
        return [raw]
    return [str(x) for x in _as_list(raw)]


def _effects(item):
    if not isinstance(item, dict):
        return []
    raw = item.get("external_effects", item.get("effects", []))
    return _as_list(raw)


def _effect_name(effect):
    if isinstance(effect, dict):
        return str(effect.get("name", effect.get("type", "effect")))
    return str(effect)


def _effect_safe(effect):
    if isinstance(effect, dict):
        if effect.get("replayable") is False or effect.get("idempotent") is False:
            return False
        if effect.get("non_idempotent") or effect.get("irreversible"):
            return False
    return True


def _blocked(item, admission):
    if not isinstance(item, dict):
        return "invalid_record"
    if admission.get("admitted") is False or admission.get("allowed") is False:
        return "admission_blocked"
    if item.get("quarantined") or item.get("isolated") or item.get("admitted") is False:
        return "quarantined_or_rejected"
    if item.get("compensable") is False or item.get("uncompensable"):
        return "uncompensable"
    if item.get("compensation_status") in ("failed", "impossible", "uncompensable"):
        return "compensation_failed"
    if item.get("status") in ("rejected", "quarantined", "blocked"):
        return "status_blocked"
    return ""


def _completed_ids(completed):
    result = {}
    for item in _as_list(completed):
        if isinstance(item, dict):
            cid = item.get("checkpoint_id", item.get("id"))
            if cid is not None:
                result[str(cid)] = item
        elif item is not None:
            result[str(item)] = {"checkpoint_id": str(item)}
    return result


def run(replay_plan: dict, batch_records: list, completed_checkpoints: list | None = None) -> dict:
    plan = _as_dict(replay_plan)
    records = _as_list(batch_records)
    admissions = _as_dict(plan.get("admissions", plan.get("admission", {})))
    completed = _completed_ids(completed_checkpoints)
    ids = [_record_id(r, i) for i, r in enumerate(records)]
    known = set(ids)
    reasons = {}
    for i, rec in enumerate(records):
        rid = ids[i]
        adm = admissions.get(rid, {}) if isinstance(admissions.get(rid, {}), dict) else {}
        why = _blocked(rec, adm)
        missing = [d for d in _deps(rec) if d not in known]
        if why:
            reasons[rid] = why
        elif missing:
            reasons[rid] = "missing_dependency:" + ",".join(sorted(missing))

    checkpoints = []
    reusable = []
    executed = []
    audit = []
    done_effects = set()
    for i, rec in enumerate(records):
        rid = ids[i]
        effects = _effects(rec)
        unsafe = [e for e in effects if not _effect_safe(e)]
        unmet = [d for d in _deps(rec) if d in reasons]
        if rid in reasons:
            decision, why = "blocked", reasons[rid]
        elif unmet:
            decision, why = "blocked", "dependency_blocked:" + ",".join(sorted(unmet))
        elif unsafe and not rec.get("effects_completed"):
            decision, why = "blocked", "unsafe_external_effect:" + ",".join(sorted(_effect_name(e) for e in unsafe))
        else:
            decision, why = "resume", "dependencies_satisfied_and_effects_safe"
        if decision == "resume":
            executed.append(rid)
            done_effects.update(_effect_name(e) for e in effects)
            reasons.pop(rid, None)
        audit.append({"record_id": rid, "decision": decision, "reason": why})

    # Recompute closure after all direct passes so dependency order is deterministic.
    changed = True
    while changed:
        changed = False
        for entry in audit:
            rid = entry["record_id"]
            if entry["decision"] == "resume":
                bad = [d for d in _deps(records[ids.index(rid)]) if d not in executed]
                if bad:
                    entry["decision"] = "blocked"
                    entry["reason"] = "dependency_not_resumable:" + ",".join(sorted(bad))
                    executed.remove(rid)
                    changed = True

    resumable = [rid for rid in ids if rid in executed]
    isolated = [rid for rid in ids if rid not in executed]
    boundaries = []
    current = []
    for rid in resumable:
        rec = records[ids.index(rid)]
        current.append(rid)
        if _effects(rec) or rec.get("checkpoint_after", True):
            cid = "cp_" + "_".join(current)
            boundaries.append({"checkpoint_id": cid, "records": list(current), "after_record": rid})
            current = []
    if current:
        cid = "cp_" + "_".join(current)
        boundaries.append({"checkpoint_id": cid, "records": list(current), "after_record": current[-1]})

    for cp in boundaries:
        cid = cp["checkpoint_id"]
        prior = completed.get(cid)
        consistent = bool(prior) and (
            prior.get("records") is None or list(prior.get("records", [])) == cp["records"]
        ) and prior.get("consistent", True) is not False and prior.get("valid", True) is not False
        if consistent:
            cp["status"] = "reused"
            reusable.append(cid)
        else:
            cp["status"] = "execute"
            checkpoints.append(cid)

    remaining = []
    for rid in resumable:
        rec = records[ids.index(rid)]
        if not rec.get("completed"):
            remaining.append(rid)
    start = remaining[0] if remaining else None
    return {
        "checkpoints": boundaries,
        "checkpoint_sequence": [cp["checkpoint_id"] for cp in boundaries],
        "executable_checkpoints": checkpoints,
        "reusable_checkpoints": reusable,
        "resume_from": start,
        "resume_start": start,
        "resumable_records": resumable,
        "isolated_records": isolated,
        "non_resumable": isolated,
        "audit": audit,
        "decisions": {a["record_id"]: a for a in audit},
        "requires_full_replay": not resumable and bool(records),
    }
