NAME = "processor_replay_compensation_planner"
CAPABILITY = "为 core/processor.py 的重放准入、批次隔离与副作用安全裁定结果生成纯函数式补偿与回滚计划，按字段依赖和外部效果顺序输出可执行补偿动作、不可补偿隔离项与重放前置条件，避免部分重放失败后留下不一致状态。"
CONSUMER = "core/processor.py"

_MISSING = object()


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, (tuple, set)):
        return list(value)
    return []


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _record_id(record):
    if isinstance(record, dict):
        rid = record.get("id")
        if rid is not None:
            return str(rid)
    return None


def _is_succeeded(record):
    status = record.get("status")
    if isinstance(status, str):
        return status.strip().lower() in ("succeeded", "success", "ok", "completed")
    return bool(record.get("succeeded", False))


def _needs_undo(record, decision):
    for source in (record, decision):
        for key in ("needs_undo", "requires_compensation", "need_compensation", "rollback_required"):
            if key in source:
                return bool(source[key])
        if "applied" in source and not source["applied"]:
            return False
        if "effect_applied" in source and not source["effect_applied"]:
            return False
        if "external_effect" in source and source["external_effect"] is False:
            return False
    return True


def _compensation_action(decision):
    for key in ("compensation", "compensation_action", "undo_action", "rollback_action"):
        if key in decision:
            value = decision[key]
            if isinstance(value, str) and value.strip():
                return value
            if isinstance(value, dict):
                action = value.get("action") or value.get("name")
                if isinstance(action, str) and action.strip():
                    return action
    return None


def _is_compensatable(decision):
    if "compensatable" in decision:
        return bool(decision["compensatable"])
    if "compensable" in decision:
        return bool(decision["compensable"])
    if "can_compensate" in decision:
        return bool(decision["can_compensate"])
    return _compensation_action(decision) is not None


def _extract_deps(plan, known_ids):
    deps = {}
    if not isinstance(plan, dict):
        return deps

    raw = plan.get("dependencies")
    if isinstance(raw, dict):
        for key, value in raw.items():
            deps[str(key)] = [str(d) for d in _as_list(value) if d is not None]

    raw_edges = plan.get("edges")
    if isinstance(raw_edges, list):
        for edge in raw_edges:
            if isinstance(edge, (list, tuple)) and len(edge) >= 2:
                before, after = str(edge[0]), str(edge[1])
                deps.setdefault(after, [])
                if before not in deps[after]:
                    deps[after].append(before)
            elif isinstance(edge, dict):
                before = edge.get("from", edge.get("source", edge.get("before")))
                after = edge.get("to", edge.get("target", edge.get("after")))
                if before is not None and after is not None:
                    before_s, after_s = str(before), str(after)
                    deps.setdefault(after_s, [])
                    if before_s not in deps[after_s]:
                        deps[after_s].append(before_s)

    nodes = plan.get("nodes")
    if isinstance(nodes, list):
        for node in nodes:
            if isinstance(node, dict) and node.get("id") is not None:
                nid = str(node["id"])
                node_deps = node.get("depends_on", node.get("dependencies", []))
                deps.setdefault(nid, [])
                for dep in _as_list(node_deps):
                    dep_s = str(dep)
                    if dep_s not in deps[nid]:
                        deps[nid].append(dep_s)

    for item in _as_list(plan.get("items")) + _as_list(plan.get("records")):
        if isinstance(item, dict) and item.get("id") is not None:
            nid = str(item["id"])
            node_deps = item.get("depends_on", item.get("dependencies", []))
            deps.setdefault(nid, [])
            for dep in _as_list(node_deps):
                dep_s = str(dep)
                if dep_s not in deps[nid]:
                    deps[nid].append(dep_s)

    order = [str(x) for x in _as_list(plan.get("order")) if x is not None]
    for rid in known_ids:
        deps.setdefault(rid, [])
    for nid in list(deps.keys()):
        if nid not in known_ids:
            known_ids.append(nid)
    return deps


def _ordered_ids(order, known_ids):
    result = []
    seen = set()
    for item in order:
        s = str(item)
        if s not in seen:
            seen.add(s)
            result.append(s)
    for s in known_ids:
        if s not in seen:
            seen.add(s)
            result.append(s)
    return result


def run(admission_results: list[dict], side_effect_decisions: list[dict], causality_plan: dict | None = None, original_payloads: list[dict] | None = None) -> dict:
    admissions = [_as_dict(r) for r in _as_list(admission_results)]
    decisions_list = [_as_dict(d) for d in _as_list(side_effect_decisions)]
    payloads = [_as_dict(p) for p in _as_list(original_payloads)]
    plan = _as_dict(causality_plan)

    decision_by_id = {}
    for d in decisions_list:
        rid = _record_id(d)
        if rid is not None and rid not in decision_by_id:
            decision_by_id[rid] = d

    payload_by_id = {}
    for p in payloads:
        rid = _record_id(p)
        if rid is not None and rid not in payload_by_id:
            payload_by_id[rid] = p

    known_ids = []
    admission_by_id = {}
    for a in admissions:
        rid = _record_id(a)
        if rid is not None:
            if rid not in admission_by_id:
                admission_by_id[rid] = a
            if rid not in known_ids:
                known_ids.append(rid)

    for d in decisions_list:
        rid = _record_id(d)
        if rid is not None and rid not in known_ids:
            known_ids.append(rid)

    deps = _extract_deps(plan, known_ids)
    order = _ordered_ids([str(x) for x in _as_list(plan.get("order")) if x is not None], known_ids)
    rank = {rid: idx for idx, rid in enumerate(order)}

    quarantine_map = {}
    compensation_candidates = {}
    replay_needed = []

    def add_quarantine(rid, reason):
        if rid not in quarantine_map:
            quarantine_map[rid] = {"id": rid, "reason": reason}
        elif reason not in quarantine_map[rid]["reason"]:
            quarantine_map[rid]["reason"] = quarantine_map[rid]["reason"] + "; " + reason

    for rid in order:
        admission = admission_by_id.get(rid)
        decision = decision_by_id.get(rid)
        payload = payload_by_id.get(rid, {})

        status = None
        if admission is not None:
            status = admission.get("status")
        elif decision is not None:
            status = decision.get("status")

        succeeded = False
        failed = False
        if isinstance(status, str):
            s = status.strip().lower()
            succeeded = s in ("succeeded", "success", "ok", "completed")
            failed = s in ("failed", "failure", "error", "rejected", "quarantined")
        elif admission is not None and "admitted" in admission:
            succeeded = bool(admission["admitted"])
        elif decision is not None:
            succeeded = _is_succeeded(decision)

        if decision is not None:
            if decision.get("quarantine") or decision.get("quarantined") or decision.get("isolate"):
                add_quarantine(rid, "side_effect_decision_requires_quarantine")
            decision_status = decision.get("status")
            if isinstance(decision_status, str) and decision_status.strip().lower() in ("quarantine", "quarantined", "blocked", "isolated"):
                add_quarantine(rid, "side_effect_decision_blocked")

        if admission is not None:
            if admission.get("quarantine") or admission.get("quarantined"):
                add_quarantine(rid, "admission_requires_quarantine")

        if succeeded:
            if decision is None:
                add_quarantine(rid, "missing_side_effect_decision")
                if rid not in replay_needed:
                    replay_needed.append(rid)
            elif not _needs_undo(admission or {}, decision):
                pass
            elif not _is_compensatable(decision):
                add_quarantine(rid, "not_compensatable")
                if rid not in replay_needed:
                    replay_needed.append(rid)
            else:
                action = _compensation_action(decision)
                if action is None:
                    add_quarantine(rid, "missing_compensation_action")
                    if rid not in replay_needed:
                        replay_needed.append(rid)
                else:
                    compensation_candidates[rid] = {"id": rid, "action": action}
        elif failed:
            if rid not in replay_needed:
                replay_needed.append(rid)
            if decision is not None and _is_succeeded(decision) and _needs_undo(admission or {}, decision):
                if _is_compensatable(decision) and _compensation_action(decision) is not None:
                    compensation_candidates[rid] = {"id": rid, "action": _compensation_action(decision)}
                else:
                    add_quarantine(rid, "failed_with_uncompensatable_effect")
        else:
            # Records without an explicit successful admission still may carry an applied external effect.
            if decision is not None and _is_succeeded(decision):
                if _needs_undo(admission or {}, decision):
                    if _is_compensatable(decision) and _compensation_action(decision) is not None:
                        compensation_candidates[rid] = {"id": rid, "action": _compensation_action(decision)}
                    else:
                        add_quarantine(rid, "applied_effect_not_compensatable")
                        if rid not in replay_needed:
                            replay_needed.append(rid)
            elif admission is None and decision is None and payload:
                if rid not in replay_needed:
                    replay_needed.append(rid)

    # Propagate unmet dependencies: a record depending on failed/quarantined/uncompensated records
    # cannot be safely replayed or compensated in isolation.
    changed = True
    while changed:
        changed = False
        for rid in order:
            record_deps = deps.get(rid, [])
            unmet = []
            for dep in record_deps:
                dep_s = str(dep)
                dep_failed = False
                dep_adm = admission_by_id.get(dep_s)
                if dep_adm is not None:
                    st = dep_adm.get("status")
                    if isinstance(st, str) and st.strip().lower() in ("failed", "failure", "error", "rejected", "quarantined"):
                        dep_failed = True
                if dep_s in quarantine_map or dep_failed:
                    unmet.append(dep_s)
            if unmet:
                reason = "unmet_dependencies:" + ",".join(sorted(set(unmet)))
                if rid not in quarantine_map:
                    add_quarantine(rid, reason)
                    changed = True
                elif reason not in quarantine_map[rid]["reason"]:
                    add_quarantine(rid, reason)
                    changed = True

    # Any record that is quarantined must not appear in executable compensations.
    compensations = []
    for rid in reversed(order):
        if rid in compensation_candidates and rid not in quarantine_map:
            compensations.append(compensation_candidates[rid])

    # Deterministic quarantine ordering follows reverse dependency order for rollback auditing,
    # with any remaining ids appended in stable order.
    quarantine = []
    seen_q = set()
    for rid in reversed(order):
        if rid in quarantine_map and rid not in seen_q:
            quarantine.append(quarantine_map[rid])
            seen_q.add(rid)
    for rid in sorted(quarantine_map.keys()):
        if rid not in seen_q:
            quarantine.append(quarantine_map[rid])
            seen_q.add(rid)

    # Replay preconditions list record identifiers that must be satisfied before replay.
    # Records that are quarantined due to unmet dependencies or missing compensation info
    # must be resolved (their dependencies satisfied / compensation handled) before replay.
    preconditions = []
    seen_p = set()
    for rid in order:
        if rid in quarantine_map:
            # Include the record itself and its unmet dependencies as preconditions to resolve.
            candidates = [rid] + [str(d) for d in deps.get(rid, [])]
            for c in candidates:
                if c not in seen_p:
                    seen_p.add(c)
                    preconditions.append(c)
        elif rid in replay_needed:
            if rid not in seen_p:
                seen_p.add(rid)
                preconditions.append(rid)

    return {
        "compensations": compensations,
        "quarantine": quarantine,
        "replay_preconditions": preconditions,
    }
