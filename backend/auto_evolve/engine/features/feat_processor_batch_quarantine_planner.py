NAME = "processor_batch_quarantine_planner"
CAPABILITY = "为 core/processor.py 在批次处理前按记录级契约异常、字段级影响范围与重放依赖生成确定性的批次隔离、局部放行与重放顺序计划，避免单条不可重放载荷污染整批可处理记录。"
CONSUMER = "core/processor.py 的批处理入口（在 processor_payload_contract_guard、processor_payload_repair_planner 与 processor_replay_admission_planner 之后调用，按返回计划执行批次放行、隔离与重放）"


def _rid(rec, idx):
    if isinstance(rec, dict):
        for k in ("id", "record_id", "key"):
            if rec.get(k) is not None:
                return str(rec[k])
    return "r%d" % idx


def _index(items, ids):
    out = {}
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict):
            continue
        for k in ("record_id", "id", "key"):
            if it.get(k) is not None:
                out[str(it[k])] = it
                break
    for i, rid in enumerate(ids):
        if rid not in out and i < len(items) and isinstance(items[i], dict):
            out[rid] = items[i]
    return out


def _list(v):
    return list(v) if isinstance(v, (list, tuple, set)) else []


def _classify(diag, adm, rec):
    src = adm or diag or {}
    action = str(src.get("action") or src.get("decision") or src.get("admission") or "").lower()
    status = str(src.get("status") or "").lower()
    replayable = src.get("replayable", src.get("can_replay", True))
    risk = str(src.get("risk") or src.get("risk_level") or "").lower()
    fields = _list(src.get("affected_fields") or src.get("fields") or (diag or {}).get("affected_fields"))
    missing = _list(src.get("missing_fields") or (diag or {}).get("missing_fields"))
    reasons = _list(src.get("reasons") or src.get("reason_codes") or (diag or {}).get("reasons"))
    if replayable is False or action in ("reject", "rejected", "deny", "block", "quarantine") or status in ("rejected", "invalid"):
        return "quarantine", "non_replayable_or_rejected", fields, reasons
    if risk in ("high", "critical") or src.get("high_risk") is True:
        return "quarantine", "high_risk", fields, reasons
    if action in ("repair", "repair_then_replay", "fix", "normalize", "repair_and_replay") or src.get("requires_repair") or src.get("can_auto_repair"):
        return "repair", "auto_repair_then_replay", fields, reasons
    if missing or action in ("upstream", "upstream_fix", "needs_upstream", "hold", "defer") or status in ("needs_upstream", "incomplete"):
        return "quarantine", "upstream_completion_required", fields, reasons
    if action in ("allow", "admit", "accept", "pass", "process") or status in ("ok", "valid", "accepted"):
        return "release", "clean_admission", fields, reasons
    if rec.get("valid") is False or rec.get("reject") is True:
        return "quarantine", "record_flagged_invalid", fields, reasons
    return "release", "default_release", fields, reasons


def _deps(rec, adm, rid):
    raw = rec.get("depends_on", rec.get("dependencies", (adm or {}).get("depends_on", [])))
    return sorted({str(d) for d in _list(raw) if str(d) != rid})


def _topo(order, deps_map, blocked):
    remaining = [r for r in order if r not in blocked]
    seq = []
    while remaining:
        ready = [r for r in remaining if all(d in seq or d in blocked or d not in deps_map for d in deps_map[r])]
        if not ready:
            ready = [remaining[0]]
        for r in ready:
            if r in remaining:
                seq.append(r)
                remaining.remove(r)
    return seq


def run(records: list[dict], diagnostics: list[dict], admissions: list[dict], replay_constraints: dict | None = None) -> dict:
    records = records if isinstance(records, list) else []
    cons = replay_constraints if isinstance(replay_constraints, dict) else {}
    ids = [_rid(r if isinstance(r, dict) else {}, i) for i, r in enumerate(records)]
    dmap = _index(diagnostics, ids)
    amap = _index(admissions, ids)
    max_size = cons.get("max_batch_size", cons.get("batch_size", 0))
    max_size = max_size if isinstance(max_size, int) and max_size > 0 else 0
    deps_map, released, repair, quarantined = {}, [], [], []
    for i, rec in enumerate(records):
        rec = rec if isinstance(rec, dict) else {}
        rid = ids[i]
        deps_map[rid] = _deps(rec, amap.get(rid), rid)
        kind, reason, fields, reasons = _classify(dmap.get(rid), amap.get(rid), rec)
        if kind == "release":
            released.append(rid)
        elif kind == "repair":
            repair.append(rid)
        else:
            quarantined.append({"record_id": rid, "reason": reason, "affected_fields": sorted(set(fields)), "details": reasons})
    qids = [q["record_id"] for q in quarantined]
    blocked = set(qids)
    changed = True
    while changed:
        changed = False
        for rid in list(released) + list(repair):
            if rid not in blocked and any(d in blocked for d in deps_map.get(rid, [])):
                blocked.add(rid)
                released = [r for r in released if r != rid]
                repair = [r for r in repair if r != rid]
                quarantined.append({"record_id": rid, "reason": "dependency_quarantined", "affected_fields": [], "details": sorted(deps_map[rid])})
                qids.append(rid)
                changed = True
    qset = set(qids)
    rel_seq = _topo(ids, deps_map, qset)
    rel_seq = [r for r in rel_seq if r in released]
    rep_seq = _topo(ids, deps_map, qset)
    rep_seq = [r for r in rep_seq if r in repair]
    batches = [rel_seq[i:i + max_size] for i in range(0, len(rel_seq), max_size)] if max_size else ([rel_seq] if rel_seq else [])
    quarantined.sort(key=lambda q: ids.index(q["record_id"]) if q["record_id"] in ids else len(ids))
    return {
        "release_batches": batches,
        "released_records": rel_seq,
        "replay_order": rep_seq,
        "repair_then_replay": rep_seq,
        "quarantined_records": quarantined,
        "quarantined_ids": qids,
        "summary": {"total": len(ids), "released": len(rel_seq), "replay": len(rep_seq), "quarantined": len(qids)},
    }
