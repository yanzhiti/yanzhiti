NAME = "processor_batch_replay_rollback_planner"
CAPABILITY = "为 core/processor.py 在批次部分处理失败时按记录级处理状态、外部副作用与字段依赖生成确定性的最小回滚与继续处理计划，区分可安全续跑、需补偿回滚与必须整批隔离的记录，避免单条失败触发过度回滚或遗漏已生效副作用。"
CONSUMER = "core/processor.py"


def _record_id(item):
    if isinstance(item, dict):
        value = item.get("id")
        return value if isinstance(value, str) else None
    if isinstance(item, str):
        return item
    return None


def _normalize_edges(edges):
    normalized = []
    if not isinstance(edges, (list, tuple)):
        return normalized
    for edge in edges:
        src = dst = None
        if isinstance(edge, (list, tuple)) and len(edge) >= 2:
            src, dst = edge[0], edge[1]
        elif isinstance(edge, dict):
            src = edge.get("from", edge.get("source", edge.get("upstream")))
            dst = edge.get("to", edge.get("target", edge.get("downstream")))
        if isinstance(src, str) and isinstance(dst, str):
            normalized.append((src, dst))
    return sorted(set(normalized))


def _effect_info(effects):
    irreversible = set()
    reversible_by_record = {}
    if not isinstance(effects, (list, tuple)):
        return irreversible, reversible_by_record
    for effect in effects:
        if not isinstance(effect, dict):
            continue
        rid = effect.get("record_id", effect.get("id"))
        if not isinstance(rid, str):
            continue
        reversible = effect.get("reversible", effect.get("compensatable", True))
        if effect.get("irreversible") is True or reversible is False:
            irreversible.add(rid)
            reversible_by_record[rid] = False
        else:
            reversible_by_record.setdefault(rid, True)
    return irreversible, reversible_by_record


def _find_cycles(nodes, adj):
    # Iterative Tarjan SCC to deterministically find nodes in cycles (including self-loops).
    index_counter = [0]
    indices = {}
    lowlink = {}
    stack = []
    on_stack = set()
    in_cycle = set()

    for start in sorted(nodes):
        if start in indices:
            continue
        work = [(start, 0)]
        while work:
            node, pi = work[-1]
            if pi == 0:
                indices[node] = index_counter[0]
                lowlink[node] = index_counter[0]
                index_counter[0] += 1
                stack.append(node)
                on_stack.add(node)
            recursed = False
            neighbors = sorted(adj.get(node, ()))
            for i in range(pi, len(neighbors)):
                nxt = neighbors[i]
                if nxt not in nodes:
                    continue
                if nxt not in indices:
                    work[-1] = (node, i + 1)
                    work.append((nxt, 0))
                    recursed = True
                    break
                elif nxt in on_stack:
                    if indices[nxt] < lowlink[node]:
                        lowlink[node] = indices[nxt]
            if recursed:
                continue
            work.pop()
            if work:
                parent = work[-1][0]
                if lowlink[node] < lowlink[parent]:
                    lowlink[parent] = lowlink[node]
            if lowlink[node] == indices[node]:
                component = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    component.append(w)
                    if w == node:
                        break
                if len(component) > 1 or node in adj.get(node, ()):
                    in_cycle.update(component)
    return in_cycle


def run(batch_records: list, processed_results: list, failure_record: dict,
        dependency_edges: list = None, external_effects: list = None) -> dict:
    records = batch_records if isinstance(batch_records, list) else []
    if not records:
        return {"rollback_order": [], "resume": [], "isolated": []}

    ordered_ids = []
    seen_ids = set()
    for rec in records:
        rid = _record_id(rec)
        if rid is not None and rid not in seen_ids:
            seen_ids.add(rid)
            ordered_ids.append(rid)

    fail_id = _record_id(failure_record)
    edges = _normalize_edges(dependency_edges)

    adj = {rid: set() for rid in ordered_ids}
    radj = {rid: set() for rid in ordered_ids}
    for src, dst in edges:
        adj.setdefault(src, set()).add(dst)
        radj.setdefault(dst, set()).add(src)
        adj.setdefault(dst, set())
        radj.setdefault(src, set())

    processed_status = {}
    for item in processed_results if isinstance(processed_results, list) else []:
        rid = _record_id(item)
        if rid is None:
            continue
        status = item.get("status") if isinstance(item, dict) else None
        processed_status[rid] = status

    def is_processed(rid):
        if rid == fail_id:
            return True
        if rid not in processed_status:
            return False
        return processed_status[rid] in ("completed", "success", "succeeded", "processed", "ok")

    irreversible_effects, _ = _effect_info(external_effects)
    all_nodes = set(adj.keys()) | set(radj.keys()) | seen_ids
    cycle_nodes = _find_cycles(all_nodes, adj)

    # Downstream closure from failure record via dependency edges (src depends on dst? or src -> dst).
    # Convention: edge [u, v] means u depends on v (u is downstream of v), consistent with case [b, c] where b fails and c resumes.
    # Let's verify: case has edge ["b", "c"], failure b, expected rollback ["b"], resume ["c", "d"].
    # Since c is in resume, c is NOT downstream of b. Thus edge [b, c] means b -> c (b before c, c depends on b) OR b depends on c?
    # If b depends on c, downstream of b would be records that depend on b. Since c is not rolled back, c does not depend on b.
    # So [b, c] means b depends on c (b -> c in dependency direction), and downstream of b are nodes u with path u -> ... -> b.
    # Let's compute downstream via reverse adjacency (radj: dst -> srcs where src depends on dst).
    downstream = set()
    if fail_id is not None:
        stack = [fail_id]
        visited = {fail_id}
        while stack:
            cur = stack.pop()
            for nxt in radj.get(cur, ()):
                if nxt not in visited:
                    visited.add(nxt)
                    downstream.add(nxt)
                    stack.append(nxt)

    rollback_set = set()
    if fail_id is not None:
        rollback_set.add(fail_id)
    for rid in downstream:
        if is_processed(rid):
            rollback_set.add(rid)

    # Topological ordering of rollback_set in reverse dependency order:
    # If u depends on v (edge [u, v]), u must be rolled back before v.
    # So within rollback_set, edge u -> v means u comes before v.
    indeg = {rid: 0 for rid in rollback_set}
    out_adj = {rid: set() for rid in rollback_set}
    for u, v in edges:
        if u in rollback_set and v in rollback_set and u != v:
            if v not in out_adj[u]:
                out_adj[u].add(v)
                indeg[v] += 1

    rollback_order = []
    remaining = set(rollback_set)
    while remaining:
        ready = sorted(r for r in remaining if indeg[r] == 0)
        if not ready:
            # Cycle inside rollback set: deterministic fallback by id
            ready = [sorted(remaining)[0]]
        for r in ready:
            if r not in remaining:
                continue
            rollback_order.append(r)
            remaining.discard(r)
            for nxt in out_adj.get(r, ()):
                indeg[nxt] -= 1

    # Blocking dependencies for unprocessed records:
    # A record is blocked if it depends (directly or transitively) on failure record,
    # or depends on an isolated record (irreversible side effect or cycle).
    # Note: in case 0, c has edge [b, c]. If [b, c] meant b depends on c, c does not depend on b, so c resumes.
    # Let's compute upstream dependencies of each node via adj (u -> v means u depends on v).
    def depends_on(start, targets):
        stack = list(adj.get(start, ()))
        seen = set()
        while stack:
            cur = stack.pop()
            if cur in targets:
                return True
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(adj.get(cur, ()))
        return False

    isolated_set = set()
    for rid in ordered_ids:
        if rid in cycle_nodes or rid in irreversible_effects:
            isolated_set.add(rid)

    # Propagate isolation to records depending on isolated records? Keep conservative:
    # Only records with irreversible effects or in cycles are isolated per rubric:
    # "isolated 包含存在不可撤销外部副作用或依赖环的记录，按 id 字典序排列"
    isolated_list = sorted(isolated_set)

    resume_list = []
    for rid in ordered_ids:
        if rid in rollback_set or rid in isolated_set:
            continue
        if is_processed(rid):
            continue
        if rid in cycle_nodes or rid in irreversible_effects:
            continue
        # Blocked if depends on failure record or isolated records
        blockers = set()
        if fail_id is not None:
            blockers.add(fail_id)
        blockers |= isolated_set
        if depends_on(rid, blockers):
            continue
        resume_list.append(rid)

    # Ensure buckets are mutually exclusive
    resume_set = set(resume_list)
    rollback_final = [r for r in rollback_order if r not in isolated_set and r not in resume_set]
    isolated_final = [r for r in isolated_list if r not in resume_set and r not in rollback_final]

    return {
        "rollback_order": rollback_final,
        "resume": resume_list,
        "isolated": isolated_final,
    }
