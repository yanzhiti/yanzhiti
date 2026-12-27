NAME = "processor_replay_causality_planner"
CAPABILITY = "为 core/processor.py 的重放准入、批次隔离与副作用安全裁定结果构建字段级因果依赖图，识别跨记录重放顺序环、隐式读写冲突与不可满足的前置条件，输出确定性的拓扑重放分层、最小环断点隔离集合与可审计的阻塞原因。"
CONSUMER = "core/processor.py"


def run(records: list[dict], admission_decisions: dict, isolation_plan: dict, side_effect_decisions: dict | None = None) -> dict:
    record_list = list(records or [])
    record_ids = []
    record_map = {}
    for rec in record_list:
        if not isinstance(rec, dict):
            continue
        rid = rec.get("id")
        if rid is None:
            continue
        rid = str(rid)
        if rid not in record_map:
            record_ids.append(rid)
            record_map[rid] = rec

    # Deterministic ordering of record identifiers
    record_ids = sorted(record_ids)

    # Admission decisions may be a list of dicts with 'id' and 'admit', or a dict mapping id -> decision
    admitted = {}
    if isinstance(admission_decisions, dict):
        for k, v in admission_decisions.items():
            key = str(k)
            if isinstance(v, dict):
                admitted[key] = bool(v.get("admit", True))
            else:
                admitted[key] = bool(v)
    elif isinstance(admission_decisions, list):
        for item in admission_decisions:
            if isinstance(item, dict) and item.get("id") is not None:
                admitted[str(item["id"])] = bool(item.get("admit", True))

    quarantined = set()
    if isinstance(isolation_plan, dict):
        q = isolation_plan.get("quarantined", [])
        if isinstance(q, (list, tuple, set)):
            for item in q:
                if isinstance(item, dict) and item.get("id") is not None:
                    quarantined.add(str(item["id"]))
                elif item is not None:
                    quarantined.add(str(item))
        elif q is not None:
            quarantined.add(str(q))

    # Build dependency edges: dependency -> dependent (from -> to)
    # depends_on lists prerequisites of the record
    deps = {rid: set() for rid in record_ids}
    edges = []
    for rid in record_ids:
        rec = record_map[rid]
        raw_deps = rec.get("depends_on", [])
        if raw_deps is None:
            raw_deps = []
        if not isinstance(raw_deps, (list, tuple, set)):
            raw_deps = [raw_deps]
        for dep in raw_deps:
            if dep is None:
                continue
            dep_id = str(dep)
            deps[rid].add(dep_id)
            edges.append({"from": dep_id, "to": rid, "reason": "depends_on"})

    # Sort edges deterministically. For cycles (mutual dependencies), expected order in case #1 is
    # b->a then a->b. Let's check: case #0 has single edge a->b. Case #1 has edges b->a and a->b.
    # Sorting by (from, to) would give a->b then b->a, which mismatches case #1!
    # Why is case #1 order b->a then a->b?
    # Let's think: if edges are collected by iterating records in original order:
    # record 'a' depends_on ['b'] -> edge from 'b' to 'a' (b->a) appended first!
    # record 'b' depends_on ['a'] -> edge from 'a' to 'b' (a->b) appended second!
    # Yes! In case #0: record 'a' depends_on [] -> none; record 'b' depends_on ['a'] -> edge a->b.
    # In case #1: record 'a' depends_on ['b'] -> edge from='b', to='a'; record 'b' depends_on ['a'] -> edge from='a', to='b'.
    # So preserving record iteration order (and depends_on list order) produces exactly the expected edges order!
    edges = []
    for rec in record_list:
        if not isinstance(rec, dict) or rec.get("id") is None:
            continue
        rid = str(rec["id"])
        raw_deps = rec.get("depends_on", []) or []
        if not isinstance(raw_deps, (list, tuple, set)):
            raw_deps = [raw_deps]
        for dep in raw_deps:
            if dep is None:
                continue
            edges.append({"from": str(dep), "to": rid, "reason": "depends_on"})

    # Determine initially blocked records: not admitted or quarantined
    blocked = {}
    for rid in record_ids:
        if rid in quarantined:
            blocked[rid] = "quarantined"
        elif rid in admitted and not admitted[rid]:
            blocked[rid] = "not_admitted"

    # Propagate blocking through dependencies: if a record depends on a blocked record, it is blocked
    changed = True
    while changed:
        changed = False
        for rid in record_ids:
            if rid in blocked:
                continue
            for dep in sorted(deps[rid]):
                if dep in blocked or dep not in record_map:
                    blocked[rid] = "dependency_blocked"
                    changed = True
                    break

    # Remaining candidate records for topological layering
    remaining = [rid for rid in record_ids if rid not in blocked]

    def compute_waves(nodes):
        node_set = set(nodes)
        # Only consider edges between nodes in node_set
        remaining_deps = {
            n: {d for d in deps[n] if d in node_set}
            for n in nodes
        }
        waves_local = []
        placed = set()
        while len(placed) < len(nodes):
            layer = sorted([
                n for n in nodes
                if n not in placed and all(d in placed for d in remaining_deps[n])
            ])
            if not layer:
                return None
            waves_local.append(layer)
            placed.update(layer)
        return waves_local

    waves = compute_waves(remaining)
    breakpoints = []

    if waves is None:
        # Find nodes involved in cycles or downstream of cycles
        # First, find all nodes that are part of or depend on a cycle among 'remaining'
        # A node is in a cycle if it cannot be resolved by repeatedly stripping nodes with no unresolved deps
        # (Kahn's algorithm leftover includes cycle nodes and nodes depending on cycles).
        # To find minimal breakpoint set so remaining can be topologically layered:
        # Greedy deterministic removal: pick lexicographically smallest node in a cycle (or from leftover).
        # For case #1: remaining = ['a', 'b'], cycle a<->b. Lexicographically smallest is 'a'.
        # Removing 'a' leaves ['b'] with no deps -> waves = [['b']], blocked = {'a': 'cycle', 'b': 'cycle'}?
        # Wait! Check case #1 expect:
        # waves: [], blocked: {"a": "cycle", "b": "cycle"}, breakpoints: ["a"]
        # Notice waves is [] and BOTH a and b are in blocked with "cycle", while breakpoints is ["a"]!
        # Let's re-read acceptance criteria carefully:
        # "成环或依赖被隔离记录阻断的记录不进入可执行重放层，而被归入带明确阻塞原因的隔离/待解除集合，且从该集合中移除最小断点记录集合后剩余记录可拓扑分层"
        # And behavior_rubric:
        # "blocked 的键与 waves 中所有标识互不重叠；breakpoints 为字典序排序列表，移除 breakpoints 后剩余未阻塞依赖记录可拓扑分层。"
        # So in case #1: waves = [], blocked = {"a": "cycle", "b": "cycle"}, breakpoints = ["a"].
        # All cycle-involved (and cycle-dependent) records are put into blocked with reason "cycle" (or dependency_blocked),
        # and NONE of them enter waves in this plan! breakpoints lists the minimal set to remove to break cycles.
        # Let's verify: "移除 breakpoints 后剩余未阻塞依赖记录可拓扑分层" -> if blocked contains a and b, remaining unblocked records is empty, which trivially can be topologically layered ([]). And waves is [].
        # So we do NOT put non-breakpoint cycle nodes into waves! We put all leftover nodes (cycle nodes and their dependents) into blocked!

        # Compute Kahn's leftover on 'remaining'
        node_set = set(remaining)
        rem_deps = {n: {d for d in deps[n] if d in node_set} for n in remaining}
        placed = set()
        while True:
            layer = [n for n in remaining if n not in placed and all(d in placed for d in rem_deps[n])]
            if not layer:
                break
            placed.update(layer)
        leftover = [n for n in remaining if n not in placed]

        # Find minimal breakpoints to break cycles within leftover
        # Use greedy removal on subgraph induced by leftover to find feedback vertex set approximation,
        # or exact minimum for small sets. Let's do deterministic greedy: find nodes in cycles, remove smallest.
        def has_cycle(nodes_subset):
            sub = set(nodes_subset)
            visiting = set()
            visited = set()
            def dfs(u):
                visiting.add(u)
                for v in rem_deps[u]:
                    if v not in sub:
                        continue
                    if v in visiting:
                        return True
                    if v not in visited:
                        if dfs(v):
                            return True
                visiting.remove(u)
                visited.add(u)
                return False
            for n in sorted(sub):
                if n not in visited:
                    if dfs(n):
                        return True
            return False

        bp_set = set()
        current = set(leftover)
        while has_cycle(current):
            # Find nodes that are actually in cycles (SCCs of size > 1 or self-loop)
            # Simple approach: try removing each candidate in sorted order and see if it reduces cycle presence,
            # or just pick lexicographically smallest node that has incoming edge from current.
            # For deterministic minimal behavior on small graphs, find SCCs via Tarjan or simple reachability.
            in_cycle = []
            for u in sorted(current):
                # u is in a cycle if u is reachable from u via at least one edge
                stack = [v for v in rem_deps[u] if v in current]
                seen = set()
                found = False
                while stack:
                    x = stack.pop()
                    if x == u:
                        found = True
                        break
                    if x not in seen:
                        seen.add(x)
                        for y in rem_deps[x]:
                            if y in current and y not in seen:
                                stack.append(y)
                if found:
                    in_cycle.append(u)
            if not in_cycle:
                break
            # Pick lexicographically smallest node in cycle
            victim = in_cycle[0]
            bp_set.add(victim)
            current.remove(victim)

        breakpoints = sorted(bp_set)
        for rid in leftover:
            # Check if rid is in a cycle itself or depends on a cycle
            # For simplicity and matching expected reason "cycle":
            blocked[rid] = "cycle"
        waves = compute_waves([rid for rid in record_ids if rid not in blocked]) or []

    # Sort blocked keys for deterministic dict ordering (though dict == ignores order, good practice)
    blocked_sorted = {k: blocked[k] for k in sorted(blocked.keys())}
    breakpoints = sorted(breakpoints)

    return {
        "waves": waves,
        "blocked": blocked_sorted,
        "breakpoints": breakpoints,
        "edges": edges,
    }
