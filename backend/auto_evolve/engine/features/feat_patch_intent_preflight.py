"""Pre-evaluation AST preflight for candidate patches against change intent."""

import ast
import re

NAME = "patch_intent_preflight"
CAPABILITY = "在候选补丁进入昂贵评估与归档门前，基于目标源码 AST 与补丁文本预检净代码差异、目标有效性及意图落实度并给出可执行的改写或放弃决策"

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _functions(source):
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return None
    return {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def _code_lines(source):
    try:
        lines = source.splitlines()
        tree = ast.parse(source)
    except (SyntaxError, ValueError, TypeError):
        return set()
    ignored = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            ignored.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return {i for i, line in enumerate(lines, 1) if line.strip() and not line.lstrip().startswith("#") and i not in ignored}


def _parse_patch(patch_text):
    files, current, old_no, new_no = {}, None, 0, 0
    for raw in str(patch_text or "").splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].strip().split("\t")[0]
            current = path[2:] if path.startswith("b/") else path
            files.setdefault(current, [])
        elif raw.startswith("@@"):
            m = _HUNK.match(raw)
            if m:
                new_no = int(m.group(1))
                old_no = new_no
        elif current is not None and raw[:1] in ("+", "-", " "):
            if raw[0] == "+":
                files[current].append((new_no, raw[1:]))
                new_no += 1
            elif raw[0] == "-":
                old_no += 1
            else:
                new_no += 1
                old_no += 1
    return files


def _enclosing(functions, lineno):
    best = None
    for name, node in functions.items():
        end = node.end_lineno or node.lineno
        if node.lineno <= lineno <= end and (best is None or node.lineno > best.lineno):
            best = node
    return best.name if best is not None else None


def _result(ok, decision, reasons, functions):
    return {"ok": ok, "decision": decision, "reasons": reasons, "target_functions": sorted(functions)}


def run(source_by_path: dict[str, str], patch_text: str, intent: dict) -> dict:
    sources = source_by_path if isinstance(source_by_path, dict) else {}
    intent = intent if isinstance(intent, dict) else {}
    target_fn = intent.get("function") or intent.get("target_function") or intent.get("function_name")
    files = _parse_patch(patch_text)
    py_files = {p: adds for p, adds in files.items() if p.endswith(".py") and p in sources and adds}
    if not py_files:
        reason = "no_py_target_files" if not any(p.endswith(".py") for p in files) else "target_file_not_in_source"
        return _result(False, "discard", [reason], set())
    touched, added_exec, parsed_ok = set(), set(), True
    for path, adds in py_files.items():
        funcs = _functions(sources[path])
        if funcs is None:
            parsed_ok = False
            continue
        base_code = _code_lines(sources[path])
        for lineno, text in adds:
            if text.strip() and not text.lstrip().startswith("#"):
                touched.update(funcs[n].name for n in funcs if funcs[n].lineno <= lineno <= (funcs[n].end_lineno or funcs[n].lineno))
                owner = _enclosing(funcs, lineno)
                if owner:
                    touched.add(owner)
            if text.strip() and not text.lstrip().startswith("#"):
                added_exec.add((path, lineno, text.strip()))
        del base_code
    if not parsed_ok:
        return _result(False, "rewrite", ["invalid_target_ast"], set())
    if not added_exec:
        return _result(False, "rewrite", ["trivial_or_no_net_code_diff"], touched)
    if target_fn and target_fn not in touched:
        return _result(False, "rewrite", ["intent_function_not_modified"], touched)
    return _result(True, "continue", [], touched)
