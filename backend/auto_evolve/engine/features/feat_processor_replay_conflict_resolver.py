NAME = "processor_replay_conflict_resolver"
CAPABILITY = "为 core/processor.py 在重放准入与批次隔离之后检测同一业务实体在原始与修复后重放路径间的字段级状态冲突，并输出确定性的合并、覆盖或拒绝裁定及可重放顺序。"
CONSUMER = "core/processor.py"


def _is_mapping(value):
    return isinstance(value, dict)


def _freeze(value):
    if isinstance(value, dict):
        return ("dict", tuple(sorted((str(k), _freeze(v)) for k, v in value.items())))
    if isinstance(value, (list, tuple)):
        return ("list", tuple(_freeze(v) for v in value))
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted((_freeze(v) for v in value), key=repr)))
    try:
        hash(value)
        return ("value", value)
    except TypeError:
        return ("repr", repr(value))


def _contains(container, item):
    target = _freeze(item)
    for entry in container:
        if _freeze(entry) == target:
            return True
    return False


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _extract_records(container):
    if container is None:
        return []
    if isinstance(container, list):
        return [r for r in container if isinstance(r, dict)]
    if isinstance(container, tuple):
        return [r for r in container if isinstance(r, dict)]
    if isinstance(container, dict):
        for key in ("records", "items", "payloads", "allowed", "quarantined", "rejected", "denied"):
            if key in container and isinstance(container[key], list):
                return [r for r in container[key] if isinstance(r, dict)]
        if "record" in container and isinstance(container["record"], dict):
            return [container["record"]]
        if "payload" in container and isinstance(container["payload"], dict):
            return [container["payload"]]
        if "id" in container:
            return [container]
    return []


def _collect_plan_entries(plan):
    allowed = []
    quarantined = []
    denied = []
    if not isinstance(plan, dict):
        return allowed, quarantined, denied

    for key in ("allowed", "admitted", "replayable", "permitted"):
        if key in plan:
            for item in _extract_records(plan[key]):
                if not _contains(allowed, item):
                    allowed.append(item)

    for key in ("quarantined", "isolated", "quarantine"):
        if key in plan:
            for item in _extract_records(plan[key]):
                if not _contains(quarantined, item):
                    quarantined.append(item)

    for key in ("rejected", "denied", "forbidden", "blocked", "refused"):
        if key in plan:
            for item in _extract_records(plan[key]):
                if not _contains(denied, item):
                    denied.append(item)

    for key in ("records", "decisions", "entries", "results"):
        if key in plan and isinstance(plan[key], list):
            for entry in plan[key]:
                if not isinstance(entry, dict):
                    continue
                rec = None
                for rk in ("record", "payload", "item"):
                    if isinstance(entry.get(rk), dict):
                        rec = entry[rk]
                        break
                if rec is None and "id" in entry:
                    rec = entry
                if rec is None:
                    continue
                status = str(entry.get("decision", entry.get("status", entry.get("action", "")))).lower()
                if entry.get("quarantined") is True or entry.get("isolated") is True or status in ("quarantine", "quarantined", "isolate", "isolated"):
                    if not _contains(quarantined, rec):
                        quarantined.append(rec)
                elif entry.get("allowed") is False or entry.get("replayable") is False or status in ("reject", "rejected", "deny", "denied", "forbid", "forbidden", "block", "blocked"):
                    if not _contains(denied, rec):
                        denied.append(rec)
                else:
                    if not _contains(allowed, rec):
                        allowed.append(rec)
    return allowed, quarantined, denied


def _matches_record(rec, candidate):
    if _freeze(rec) == _freeze(candidate):
        return True
    if not isinstance(rec, dict) or not isinstance(candidate, dict):
        return False
    for marker in ("_record_index", "_index", "record_index", "input_index"):
        if marker in candidate and marker in rec:
            return candidate[marker] == rec[marker]
    if "id" in rec and "id" in candidate:
        if rec["id"] != candidate["id"]:
            return False
        for vf in ("version", "updated_at"):
            if vf in rec and vf in candidate and rec[vf] != candidate[vf]:
                return False
        return True
    return False


def _is_quarantined(rec, quarantined, denied):
    for q in quarantined:
        if _matches_record(rec, q):
            return True
    for d in denied:
        if _matches_record(rec, d):
            return True
    if rec.get("quarantined") is True or rec.get("isolated") is True:
        return True
    status = str(rec.get("status", rec.get("admission", ""))).lower()
    if status in ("quarantined", "quarantine", "rejected", "denied", "forbidden", "blocked"):
        return True
    return False


def _version_sort_key(value):
    if value is None:
        return (0, 0, "")
    if isinstance(value, bool):
        return (1, int(value), "")
    if isinstance(value, (int, float)):
        return (1, value, "")
    return (2, 0, str(value))


def _version_rank(values):
    return tuple(_version_sort_key(v) for v in values)


def _merge_records(records):
    merged = {}
    for rec in records:
        for k, v in rec.items():
            if k.startswith("_"):
                continue
            if k not in merged:
                merged[k] = v
            elif _freeze(merged[k]) != _freeze(v):
                return None
    return merged


def run(records: list[dict], replay_plan: dict, entity_key_fields: tuple[str, ...] = ("id",), version_fields: tuple[str, ...] = ("version", "updated_at")) -> dict:
    entity_fields = tuple(entity_key_fields) if entity_key_fields else ("id",)
    ver_fields = tuple(version_fields) if version_fields else ()

    allowed, quarantined, denied = _collect_plan_entries(replay_plan)
    has_allowed_list = isinstance(replay_plan, dict) and any(
        k in replay_plan for k in ("allowed", "admitted", "replayable", "permitted")
    )

    groups_map = {}
    group_order = []

    for rec in records:
        if not isinstance(rec, dict):
            continue
        if _is_quarantined(rec, quarantined, denied):
            continue
        if has_allowed_list and allowed and not any(_matches_record(rec, a) for a in allowed):
            continue

        key_vals = [rec.get(f) for f in entity_fields]
        ver_vals = [rec.get(f) for f in ver_fields if f in rec]
        gk = (_freeze(key_vals), _freeze(ver_vals))
        if gk not in groups_map:
            groups_map[gk] = {
                "key": list(key_vals),
                "version": list(ver_vals),
                "records": [],
            }
            group_order.append(gk)
        groups_map[gk]["records"].append(rec)

    groups_out = []
    replay_order = []
    rejected = []

    for gk in group_order:
        info = groups_map[gk]
        recs = info["records"]
        merged = _merge_records(recs)

        if merged is not None:
            decision = "merge"
            groups_out.append({
                "key": info["key"],
                "version": info["version"],
                "records": [dict(r) for r in recs],
                "decision": decision,
                "merged": dict(merged),
            })
            replay_order.append(dict(merged))
        else:
            # 字段存在矛盾：按明确版本优先级选择单一可重放来源，否则拒绝冲突记录
            ranked = sorted(
                enumerate(recs),
                key=lambda pair: (_version_rank([pair[1].get(f) for f in ver_fields if f in pair[1]]), -pair[0]),
                reverse=True,
            )
            chosen = ranked[0][1] if ranked else None
            # 检查最高版本来源之间是否仍存在互相矛盾的字段值
            if chosen is not None:
                top_ver = _version_rank([chosen.get(f) for f in ver_fields if f in chosen])
                top_candidates = [
                    r for r in recs
                    if _version_rank([r.get(f) for f in ver_fields if f in r]) == top_ver
                ]
                top_merged = _merge_records(top_candidates)
            else:
                top_merged = None

            if top_merged is not None and chosen is not None:
                groups_out.append({
                    "key": info["key"],
                    "version": info["version"],
                    "records": [dict(r) for r in recs],
                    "decision": "override",
                    "merged": dict(top_merged),
                })
                replay_order.append(dict(top_merged))
            else:
                groups_out.append({
                    "key": info["key"],
                    "version": info["version"],
                    "records": [dict(r) for r in recs],
                    "decision": "reject",
                    "merged": {},
                })
                for r in recs:
                    rejected.append(dict(r))

    # 按实体版本优先级稳定排列可执行重放序列
    indexed_replay = list(enumerate(replay_order))
    indexed_replay.sort(
        key=lambda pair: (
            _version_rank([pair[1].get(f) for f in ver_fields if f in pair[1]]),
            tuple(str(pair[1].get(f, "")) for f in entity_fields),
            pair[0],
        )
    )
    replay_order = [item for _, item in indexed_replay]

    return {
        "groups": groups_out,
        "replay_order": replay_order,
        "rejected": rejected,
    }
