"""Plan non-neutral, observable behavior directions escaping fitness NEUTRAL loops."""
import ast

NAME = "fitness_neutral_escape_planner"
CAPABILITY = (
    "针对 fitness_no_lift:NEUTRAL 与低采纳率门拒证据，按目标源码可观测行为面与既有意图覆盖度"
    "生成非中性、可验证的差异化行为变更方向并抑制同目标重复中性探索"
)
_NEUTRAL = ("neutral", "no_lift", "no lift", "fitness_no_lift")


def _text(value):
    return str(value or "").strip()


def _target(item):
    if not isinstance(item, dict):
        return ""
    for key in ("target", "file", "path", "target_file", "source_file"):
        if item.get(key):
            return _text(item[key])
    return ""


def _func(item):
    if not isinstance(item, dict):
        return ""
    for key in ("function", "func", "function_name", "symbol"):
        if item.get(key):
            return _text(item[key])
    return ""


def _kind(item):
    text = " ".join(_text(item.get(k)) for k in ("change_type", "kind", "category", "intent", "summary", "description")) if isinstance(item, dict) else ""
    low = text.lower()
    if any(w in low for w in ("guard", "valid", "check", "校验", "检查", "input_guard")):
        return "validation_guard"
    if any(w in low for w in ("return", "output", "schema", "返回", "输出")):
        return "return_contract"
    if any(w in low for w in ("branch", "condition", "分支", "条件")):
        return "branch_outcome"
    if any(w in low for w in ("error", "exception", "raise", "异常", "错误")):
        return "error_semantics"
    return "behavior_transform"


def _observable_surfaces(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return []
    surfaces = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            returns = [n for n in ast.walk(node) if isinstance(n, ast.Return) and n.value is not None]
            raises = [n for n in ast.walk(node) if isinstance(n, ast.Raise)]
            branches = [n for n in ast.walk(node) if isinstance(n, ast.If)]
            calls = sorted({n.func.id for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)})
            if returns:
                surfaces.append((node.name, "return_contract", f"{node.name} 返回值契约与边界输出", returns[0].lineno))
            if branches:
                surfaces.append((node.name, "branch_outcome", f"{node.name} 条件分支的可观测结果差异", branches[0].lineno))
            if raises or "raise" in calls:
                surfaces.append((node.name, "error_semantics", f"{node.name} 异常触发条件与错误语义", (raises[0].lineno if raises else node.lineno)))
    return surfaces


def _neutral_counts(feedback):
    counts = {}
    for item in feedback if isinstance(feedback, list) else []:
        if not isinstance(item, dict):
            continue
        blob = " ".join(_text(v) for v in item.values()).lower()
        if any(mark in blob for mark in _NEUTRAL):
            key = (_target(item), _func(item))
            counts[key] = counts.get(key, 0) + 1
    return counts


def run(rejection_digest: dict, intents: list, source_contexts: dict, fitness_feedback: list, max_directions: int = 5) -> dict:
    contexts = source_contexts if isinstance(source_contexts, dict) else {}
    usable = {str(k): v for k, v in contexts.items() if isinstance(v, str) and v.strip() and _observable_surfaces(v)}
    if not usable:
        return {"status": "unplannable", "reason": "missing_usable_source_context", "directions": [], "suppressed_intents": [], "deprioritized_templates": []}
    try:
        limit = max(1, int(max_directions))
    except (TypeError, ValueError):
        limit = 5
    neutral = _neutral_counts(fitness_feedback)
    covered, template_groups, suppressed = set(), {}, []
    for item in intents if isinstance(intents, list) else []:
        if not isinstance(item, dict):
            continue
        key = (_target(item), _func(item), _kind(item))
        covered.add(key)
        if key[2] == "validation_guard":
            group = template_groups.setdefault((key[0], key[1]), [])
            group.append(item)
    for key, group in sorted(template_groups.items()):
        if len(group) > 1:
            for item in group[1:]:
                suppressed.append({"target": key[0], "function": key[1], "reason": "semantic_duplicate_validation_template"})
    directions = []
    for target in sorted(usable):
        for func, kind, desc, line in _observable_surfaces(usable[target]):
            if (target, func, kind) in covered:
                continue
            penalty = neutral.get((target, func), 0)
            score = 100 - penalty * 25 - (15 if kind == "validation_guard" else 0)
            directions.append({
                "target": target, "function": func, "change_type": kind, "line": line,
                "direction": desc, "expected_observable_delta": f"{kind} 可观测输出/分支/异常行为发生可断言变化",
                "priority_score": score, "neutral_history_count": penalty,
                "avoid_repeat_neutral": penalty > 0,
            })
    directions.sort(key=lambda d: (-d["priority_score"], d["neutral_history_count"], d["target"], d["function"], d["change_type"]))
    deprioritized = sorted({f"{t}::{f}" for (t, f), n in neutral.items() if n > 0})
    return {
        "status": "ok", "reason": "", "directions": directions[:limit],
        "suppressed_intents": suppressed, "deprioritized_templates": deprioritized,
    }
