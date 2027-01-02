"""Audit change-intent targetability before patch synthesis."""
import ast

NAME = "evidence_targetability_auditor"
CAPABILITY = (
    "在生成变更意图前审计目标文件与函数标识的可落地性，识别 __init__.py、"
    "占位“主处理函数”、重复意图模板及不可区分预期差异等伪目标信号，"
    "输出可验证目标改写或换目标决策与证据链。"
)
CONSUMER = (
    "auto_evolve/engine/diff_intent_synthesizer.py 的意图合成出口（在候选意图写入任务队列前调用），"
    "并由 auto_evolve/engine/patch_intent_preflight.py 在补丁预检前复用其目标可落地性结论"
)

_PLACEHOLDERS = {
    "主处理函数", "main_handler", "handle_main", "main_process", "process_main",
    "placeholder", "todo", "stub", "dummy", "handler", "process", "run_main",
}
_FUNC_KEYS = ("function", "function_name", "target_function", "func_name", "symbol")
_DIFF_KEYS = ("expected_diff", "expected_change", "expected_delta")


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _first(item, keys):
    for key in keys:
        if isinstance(item, dict) and _text(item.get(key)):
            return _text(item[key])
    return ""


def _functions(source):
    try:
        tree = ast.parse(source or "")
    except (SyntaxError, ValueError, TypeError, MemoryError):
        return [], False
    names = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.append(node.name)
    return sorted(set(names)), True


def _is_init(path):
    return path.replace("\\", "/").rstrip("/").endswith("__init__.py")


def _is_placeholder(name, path):
    low = name.lower()
    return (
        not name
        or name in _PLACEHOLDERS
        or low in _PLACEHOLDERS
        or "主处理" in name
        or "placeholder" in low
        or "占位" in name
        or (_is_init(path) and low in {"main", "run", "handle", "process"})
    )


def _alternatives(path, functions, placeholder):
    pool = [n for n in functions if not _is_placeholder(n, path)]
    if pool:
        return [{"target_file": path, "function": n} for n in pool[:3]]
    return [{"action": "switch_target", "avoid_file": path,
             "reason": "no_non_placeholder_function_in_snapshot"}]


def _audit_one(index, item, snapshots, diff_counts):
    item = item if isinstance(item, dict) else {}
    intent_id = item.get("id", item.get("intent_id", index))
    path = _first(item, ("target_file", "file", "path", "target"))
    func = _first(item, _FUNC_KEYS)
    expected = _first(item, _DIFF_KEYS)
    reasons, evidence = [], []
    alternatives = []
    source = snapshots.get(path, "") if isinstance(snapshots, dict) else ""
    functions, parsed = _functions(source if isinstance(source, str) else "")

    if not path or path not in snapshots:
        reasons.append("missing_target_snapshot")
        evidence.append({"signal": "snapshot", "target_file": path, "present": False})
    elif not parsed:
        reasons.append("unparseable_target_source")
        evidence.append({"signal": "ast_parse", "target_file": path, "parsed": False})
    if _is_init(path):
        reasons.append("init_py_pseudo_target")
        evidence.append({"signal": "file_kind", "target_file": path, "is_init": True})
    if _is_placeholder(func, path):
        reasons.append("placeholder_function_identifier")
        evidence.append({"signal": "function_identifier", "function": func})
    elif parsed and func not in functions:
        reasons.append("function_not_found_in_target")
        evidence.append({"signal": "ast_lookup", "function": func, "available": functions[:10]})

    if not expected:
        reasons.append("missing_expected_diff")
        evidence.append({"signal": "verification_contract", "expected_diff": ""})
    elif diff_counts.get(expected, 0) > 1:
        reasons.append("indistinguishable_expected_diff")
        evidence.append({"signal": "expected_diff_frequency", "count": diff_counts[expected]})

    if reasons:
        alternatives = _alternatives(path, functions, func)
        if _is_init(path) or path not in snapshots or not parsed:
            alternatives = [a for a in alternatives if a.get("action") == "switch_target"] or [
                {"action": "switch_target", "avoid_file": path,
                 "reason": "target_file_not_actionable"}
            ]
        decision = "switch_target" if _is_init(path) or not alternatives or alternatives[0].get("action") == "switch_target" else "rewrite_target"
        executable = False
    else:
        decision = "proceed_to_patch_synthesis"
        executable = True

    return {
        "intent_id": intent_id,
        "target_file": path,
        "function": func,
        "executable": executable,
        "can_enter_patch_synthesis": executable,
        "decision": decision,
        "reasons": reasons,
        "alternative_targets": alternatives,
        "evidence_chain": evidence,
    }


def run(intent_batch: list[dict], target_snapshots: dict[str, str],
        rejection_digest: dict, failure_ledger: dict | None = None) -> dict:
    batch = intent_batch if isinstance(intent_batch, list) else []
    snapshots = target_snapshots if isinstance(target_snapshots, dict) else {}
    digest = rejection_digest if isinstance(rejection_digest, dict) else {}
    ledger = failure_ledger if isinstance(failure_ledger, dict) else {}

    diff_counts = {}
    for raw in batch:
        expected = _first(raw if isinstance(raw, dict) else {}, _DIFF_KEYS)
        if expected:
            diff_counts[expected] = diff_counts.get(expected, 0) + 1

    results = [_audit_one(i, raw, snapshots, diff_counts) for i, raw in enumerate(batch)]
    executable_ids = [r["intent_id"] for r in results if r["executable"]]
    blocked_ids = [r["intent_id"] for r in results if not r["executable"]]
    reasons = {}
    for r in results:
        for reason in r["reasons"]:
            reasons[reason] = reasons.get(reason, 0) + 1

    return {
        "results": results,
        "audits": results,
        "executable_intent_ids": executable_ids,
        "blocked_intent_ids": blocked_ids,
        "summary": {
            "total": len(results),
            "executable": len(executable_ids),
            "blocked": len(blocked_ids),
            "reason_counts": reasons,
        },
        "context_evidence": {
            "rejection_reasons": digest.get("reasons", digest.get("gate_rejections", {})),
            "acceptance_rate": digest.get("acceptance_rate"),
            "ledger_entries": len(ledger),
        },
    }
