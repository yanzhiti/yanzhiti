NAME = "processor_replay_side_effect_guard"
CAPABILITY = "为 core/processor.py 的重放与批次隔离结果提供纯函数式副作用安全裁定，识别非幂等操作、重复外部效果与不可重放顺序依赖，输出可执行的去重、补偿、隔离或放行决策。"
CONSUMER = "core/processor.py"


def run(records: list[dict], replay_plan: dict, prior_effects: list[dict] | None = None, policy: dict | None = None) -> dict:
    records = records or []
    replay_plan = replay_plan or {}
    prior_effects = prior_effects or []
    policy = policy or {}

    non_idempotent_types = set(policy.get("non_idempotent") or [])

    # 已确认执行的外部效果集合：(key, type)
    executed_effects = set()
    for effect in prior_effects:
        if isinstance(effect, dict):
            executed_effects.add((effect.get("key"), effect.get("type")))

    # 记录索引与顺序规划
    record_map = {}
    record_ids = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rec_id = rec.get("id")
        if rec_id is None:
            continue
        if rec_id not in record_map:
            record_ids.append(rec_id)
        record_map[rec_id] = rec

    planned_order = replay_plan.get("order")
    ordered_ids = []
    seen_ordered = set()
    if isinstance(planned_order, list):
        for rec_id in planned_order:
            if rec_id in record_map and rec_id not in seen_ordered:
                ordered_ids.append(rec_id)
                seen_ordered.add(rec_id)
    for rec_id in record_ids:
        if rec_id not in seen_ordered:
            ordered_ids.append(rec_id)
            seen_ordered.add(rec_id)

    # 排序辅助：优先按 replay_plan.order，其次按记录 order 字段，最后保持稳定
    def _sort_key(item):
        rec_id, rec = item
        order_val = rec.get("order")
        if not isinstance(order_val, (int, float)) or isinstance(order_val, bool):
            order_val = 0
        plan_pos = ordered_ids.index(rec_id) if rec_id in ordered_ids else len(ordered_ids)
        return (order_val, plan_pos)

    sorted_items = sorted(record_map.items(), key=_sort_key)

    allow = []
    dedupe = []
    isolate = []
    confirm = []
    reasons = {}

    # 跟踪本次裁定中已保留的有效幂等键，用于去重
    seen_keys_in_batch = {}

    for rec_id, rec in sorted_items:
        key = rec.get("key")
        op_type = rec.get("type")
        has_key = key is not None and key != ""
        is_non_idempotent = op_type in non_idempotent_types
        has_compensation = bool(rec.get("compensation") or rec.get("compensate") or rec.get("compensation_info"))

        # 1. 已被 prior_effects 确认执行的相同 key + type：不得再次直接放行
        if has_key and (key, op_type) in executed_effects:
            reasons[rec_id] = "already_executed"
            continue

        # 2. 非幂等且无幂等键：必须有补偿信息才可考虑确认，否则隔离
        if is_non_idempotent and not has_key:
            if has_compensation:
                confirm.append(rec_id)
                reasons[rec_id] = "non_idempotent_requires_confirmation"
            else:
                isolate.append(rec_id)
                reasons[rec_id] = "non_idempotent_unkeyed"
            continue

        # 3. 非幂等但有幂等键：若批次内重复则去重，否则可放行（依赖幂等键去重）
        if has_key:
            if key in seen_keys_in_batch:
                dedupe.append(rec_id)
                reasons[rec_id] = "duplicate_idempotency_key"
                continue
            seen_keys_in_batch[key] = rec_id

        # 4. 非幂等且有补偿但无幂等键的情况已在上面处理；其余非幂等带键操作放行
        allow.append(rec_id)
        reasons[rec_id] = "safe_to_execute"

    # 确保 reasons 的键恰好等于全部输入记录 id（包括未进入 sorted_items 的异常情况）
    for rec in records:
        if isinstance(rec, dict):
            rec_id = rec.get("id")
            if rec_id is not None and rec_id not in reasons:
                isolate.append(rec_id)
                reasons[rec_id] = "invalid_record"

    return {
        "allow": allow,
        "dedupe": dedupe,
        "isolate": isolate,
        "confirm": confirm,
        "reasons": reasons,
    }
