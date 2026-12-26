"""Plan diverse, non-blocked intent batches before preflight."""
from collections import Counter

NAME = "intent_target_diversity_planner"
CAPABILITY = "按目标、变更类型与函数集中度重排候选意图，规避封锁并报告配额缺口"


def _key(item, index):
    if not isinstance(item, dict):
        return ("", "", "", str(index))
    target = str(item.get("target") or item.get("file") or item.get("path") or "")
    kind = str(item.get("kind") or item.get("intent_type") or item.get("type") or "")
    func = str(item.get("function") or item.get("function_name") or item.get("symbol") or "")
    ident = str(item.get("id") or item.get("intent_id") or index)
    return (target, kind, func, ident)


def _blocked(item, ledger):
    if not isinstance(item, dict):
        return True
    if item.get("blocked") is True:
        return True
    target = str(item.get("target") or item.get("file") or item.get("path") or "")
    sig = item.get("signature") or item.get("failure_signature")
    targets = ledger.get("blocked_targets") or ledger.get("blocked_target_files") or []
    sigs = ledger.get("blocked_signatures") or ledger.get("blocked") or []
    if isinstance(targets, dict):
        targets = [k for k, v in targets.items() if v]
    if isinstance(sigs, dict):
        sigs = [k for k, v in sigs.items() if v]
    if target and target in targets:
        return True
    return sig is not None and sig in sigs


def _digest_targets(digest):
    if not isinstance(digest, dict):
        return set()
    raw = digest.get("overconcentrated_targets") or digest.get("concentrated_targets") or []
    return set(raw) if isinstance(raw, (list, tuple, set)) else set()


def run(intents, rejection_digest=None, failure_ledger=None, max_per_target=2, max_per_kind=3, limit=12):
    ledger = failure_ledger if isinstance(failure_ledger, dict) else {}
    hot_targets = _digest_targets(rejection_digest)
    max_t = max(1, int(max_per_target)) if isinstance(max_per_target, int) else 2
    max_k = max(1, int(max_per_kind)) if isinstance(max_per_kind, int) else 3
    cap = max(0, int(limit)) if isinstance(limit, int) else 12
    eligible, blocked = [], []
    for i, item in enumerate(intents or []):
        (blocked if _blocked(item, ledger) else eligible).append((_key(item, i), item))
    eligible.sort(key=lambda pair: (pair[0][0] in hot_targets, pair[0]))
    t_count, k_count, f_count = Counter(), Counter(), Counter()
    recommended, deferred = [], []
    for key, item in eligible:
        target, kind, func, _ = key
        if len(recommended) < cap and t_count[target] < max_t and k_count[kind] < max_k:
            recommended.append(item)
            t_count[target] += 1
            k_count[kind] += 1
            f_count[(target, func)] += 1
        else:
            deferred.append(item)
    covered_t = len({str(x.get("target") or x.get("file") or x.get("path") or "") for x in recommended if isinstance(x, dict)})
    covered_k = len({str(x.get("kind") or x.get("intent_type") or x.get("type") or "") for x in recommended if isinstance(x, dict)})
    return {
        "recommended": recommended,
        "deferred": deferred,
        "blocked": [item for _, item in sorted([(_key(x, i), x) for i, x in enumerate(intents or []) if _blocked(x, ledger)], key=lambda p: p[0])],
        "shortfall": max(0, cap - len(recommended)),
        "stats": {
            "input_count": len(intents or []),
            "recommended_count": len(recommended),
            "deferred_count": len(deferred),
            "blocked_count": len(intents or []) - len(eligible),
            "covered_targets": covered_t,
            "covered_kinds": covered_k,
            "max_target_function_count": max(f_count.values()) if f_count else 0,
        },
    }
