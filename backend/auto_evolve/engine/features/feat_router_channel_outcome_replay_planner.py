NAME = "router_channel_outcome_replay_planner"
CAPABILITY = "为 experience_router 将历史候选排序、降级决策与后续通道执行结果按任务上下文对齐回放，识别排序有效但执行失配、降级过度保守与探索保留不足三类偏差，并输出确定性的下次候选顺序调整与重放约束。"
CONSUMER = "dual_model_gateway/experience_router.py"


def run(routing_records: list[dict], channel_catalog: list[dict], policy_constraints: dict | None = None) -> dict:
    if not routing_records:
        return {"order": [], "bias": [], "constraints": {}}

    constraints = policy_constraints if isinstance(policy_constraints, dict) else {}
    catalog_ids = []
    for entry in channel_catalog or []:
        if isinstance(entry, dict) and "id" in entry:
            cid = entry["id"]
            if isinstance(cid, str) and cid not in catalog_ids:
                catalog_ids.append(cid)

    forbidden = set()
    blocked = set()
    for key in ("forbidden", "forbidden_channels", "banned", "banned_channels", "disabled", "disabled_channels"):
        values = constraints.get(key)
        if isinstance(values, (list, tuple, set)):
            forbidden.update(v for v in values if isinstance(v, str))
    for key in ("blocked", "blocked_channels", "blocklist", "deny", "denylist"):
        values = constraints.get(key)
        if isinstance(values, (list, tuple, set)):
            blocked.update(v for v in values if isinstance(v, str))
    disallowed = forbidden | blocked

    def allowed(cid):
        return isinstance(cid, str) and cid not in disallowed

    def task_key(rec):
        task = rec.get("task")
        if isinstance(task, (str, int, float, bool)) or task is None:
            return ("scalar", repr(task))
        return ("repr", repr(task))

    groups = {}
    group_order = []
    for rec in routing_records:
        if not isinstance(rec, dict):
            continue
        key = task_key(rec)
        if key not in groups:
            groups[key] = []
            group_order.append(key)
        groups[key].append(rec)

    ranking_bias = False
    execution_mismatch_bias = False
    demotion_bias = False
    exploration_bias = False

    preferred = {}
    preferred_rank = {}
    order_pool = []

    def note_candidate(cid):
        if allowed(cid) and cid not in order_pool:
            order_pool.append(cid)

    for key in group_order:
        records = groups[key]
        last_ranked = []
        last_demoted = []
        succeeded_channels = []
        failed_high = False
        lower_success = False
        demoted_success = False
        demoted_present = False
        unexecuted_ranked = False
        executed_but_unranked_success = False

        for rec in records:
            ranked = [c for c in (rec.get("ranked") or []) if isinstance(c, str)]
            demoted = [c for c in (rec.get("demoted") or []) if isinstance(c, str)]
            executed = [c for c in (rec.get("executed") or []) if isinstance(c, str)]
            succeeded = rec.get("succeeded")
            if not isinstance(succeeded, str) or not succeeded:
                succeeded = None

            last_ranked = ranked
            last_demoted = demoted
            if demoted:
                demoted_present = True

            for cid in ranked:
                note_candidate(cid)
            for cid in demoted:
                note_candidate(cid)
            for cid in executed:
                note_candidate(cid)
            if succeeded is not None:
                note_candidate(succeeded)

            if succeeded is not None:
                if succeeded not in succeeded_channels:
                    succeeded_channels.append(succeeded)
                if succeeded in demoted:
                    demoted_success = True
                if succeeded in executed and succeeded not in ranked and succeeded not in demoted:
                    executed_but_unranked_success = True

            failed_in_ranked = []
            for cid in ranked:
                if cid == succeeded:
                    continue
                if cid in executed or not executed:
                    failed_in_ranked.append(cid)

            if failed_in_ranked and succeeded is not None:
                positions = [ranked.index(c) for c in failed_in_ranked]
                succ_pos = ranked.index(succeeded) if succeeded in ranked else len(ranked)
                if any(p < succ_pos for p in positions) or succeeded not in ranked:
                    failed_high = True
                if succeeded in ranked and any(p < succ_pos for p in positions):
                    lower_success = True
                if succeeded in demoted:
                    lower_success = True
                if succeeded not in executed and executed:
                    execution_mismatch_bias = True

            if ranked and executed and succeeded is not None:
                if succeeded not in executed and ranked[0] in executed:
                    execution_mismatch_bias = True

        if failed_high and lower_success:
            ranking_bias = True

        if demoted_success:
            demotion_bias = True

        if demoted_present and not demoted_success and succeeded_channels:
            for rec in records:
                ranked = [c for c in (rec.get("ranked") or []) if isinstance(c, str)]
                executed = [c for c in (rec.get("executed") or []) if isinstance(c, str)]
                demoted = [c for c in (rec.get("demoted") or []) if isinstance(c, str)]
                if ranked and executed and ranked[0] in executed and rec.get("succeeded") not in (None, ranked[0]):
                    if any(d not in executed for d in demoted):
                        exploration_bias = True

        if unexecuted_ranked or executed_but_unranked_success:
            execution_mismatch_bias = True

        for cid in succeeded_channels:
            if not allowed(cid):
                continue
            if cid not in preferred or len(succeeded_channels) < preferred_rank.get(cid, 10**9):
                preferred[cid] = True
                preferred_rank[cid] = 0

    bias = []
    if ranking_bias:
        bias.append("ranking")
    if execution_mismatch_bias:
        bias.append("execution_mismatch")
    if demotion_bias:
        bias.append("demotion")
    if exploration_bias:
        bias.append("exploration")

    if not bias:
        return {"order": [], "bias": [], "constraints": {}}

    verified = []
    for key in group_order:
        for rec in groups[key]:
            succ = rec.get("succeeded")
            if isinstance(succ, str) and succ and allowed(succ) and succ not in verified:
                verified.append(succ)

    final_order = []
    for cid in verified:
        if cid not in final_order:
            final_order.append(cid)
    for cid in order_pool:
        if allowed(cid) and cid not in final_order:
            final_order.append(cid)

    return {"order": final_order, "bias": bias, "constraints": {}}
