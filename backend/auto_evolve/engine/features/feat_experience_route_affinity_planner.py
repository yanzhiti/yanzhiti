# -*- coding: utf-8 -*-
"""Deterministic route-affinity ranking for experience-aware routing.

Pure function used by ``dual_model_gateway/experience_router.py`` to rank
candidate routes from historical success and task-feature affinity, producing
a stable fallback order without mutating inputs.
"""

NAME = "experience_route_affinity_planner"
CAPABILITY = (
    "基于历史路由经验与任务特征为 experience_router 计算候选通道亲和度"
    "并给出可解释的确定性排序与降级顺序"
)
CONSUMER = (
    "dual_model_gateway/experience_router.py ExperienceRouter.should_upgrade 在升级判定前调用 "
    "feature_registry.call(\"experience_route_affinity_planner\", ...) 做通道亲和度排序"
)


def _success_rate(exp):
    success = exp.get("successes", exp.get("success", 0))
    failure = exp.get("failures", exp.get("failure", 0))
    try:
        success = float(success)
        failure = float(failure)
    except (TypeError, ValueError):
        return 0.0
    total = success + failure
    return (success / total) if total > 0 else 0.0


def _match(exp, task_features):
    tags = set(str(t) for t in (task_features.get("tags") or []))
    exp_tags = set(str(t) for t in (exp.get("task_tags") or exp.get("tags") or []))
    if not tags:
        return 0.0
    return len(tags & exp_tags) / float(len(tags))


def run(experiences: list[dict], task_features: dict,
        candidate_routes: list[str], constraints: dict | None = None) -> dict:
    features = task_features if isinstance(task_features, dict) else {}
    cons = constraints if isinstance(constraints, dict) else {}
    disabled = set(str(r) for r in (cons.get("disabled") or []))
    candidates = []
    for route in candidate_routes or []:
        name = str(route)
        if name and name not in candidates and name not in disabled:
            candidates.append(name)
    if not candidates:
        return {"ordered": [], "affinity": {}, "reasons": ["no_candidate_route"]}

    stats = {}
    for exp in experiences or []:
        if not isinstance(exp, dict):
            continue
        route = str(exp.get("route") or exp.get("model") or "")
        if route:
            stats.setdefault(route, []).append(exp)

    affinity = {}
    for route in candidates:
        items = stats.get(route, [])
        if items:
            rate = sum(_success_rate(e) for e in items) / len(items)
            match = sum(_match(e, features) for e in items) / len(items)
        else:
            rate, match = 0.0, 0.0
        affinity[route] = round(0.6 * rate + 0.4 * match, 6)

    ordered = sorted(candidates, key=lambda r: (-affinity[r], r))
    reasons = [f"{r}:affinity={affinity[r]:.3f}" for r in ordered]
    return {
        "ordered": ordered,
        "fallback_order": ordered[1:],
        "affinity": affinity,
        "reasons": reasons,
        "disabled": sorted(disabled),
    }
