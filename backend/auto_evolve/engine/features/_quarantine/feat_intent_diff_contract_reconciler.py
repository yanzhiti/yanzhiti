import ast
import copy

NAME = "intent_diff_contract_reconciler"
CAPABILITY = "在生成候选意图后、进入补丁生成前，校验并改写意图、目标符号与预期差异之间的一致性，剔除占位函数、包初始化文件、错配预期差异和不可区分验收条件，输出带可观测行为契约的可执行意图或换目标决策。"
CONSUMER = "auto_evolve/engine/agent_dev.py 中调用 diff_intent_synthesizer 生成候选变更意图之后、构造补丁生成提示词之前的意图筛选与提示词组装函数"
PLACEHOLDERS = {"主处理函数", "main_handler", "handle_request", "process", "placeholder", "todo", "pass"}


def _symbols(source):
    try:
        tree = ast.parse(source or "")
    except Exception:
        return {}
    result = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = [n for n in node.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str))]
            placeholder = not body or all(isinstance(n, (ast.Pass, ast.Ellipsis)) or (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant) and n.value.value is Ellipsis) for n in body)
            result[node.name] = {"placeholder": placeholder, "lineno": node.lineno}
    return result


def _kind(text):
    t = str(text or "").lower()
    if any(k in t for k in ("dedup", "去重", "重复")):
        return "dedup"
    if any(k in t for k in ("校验", "验证", "validate", "validation", "检查")):
        return "validation"
    if any(k in t for k in ("错误", "异常", "error", "raise", "exception")):
        return "error_handling"
    if any(k in t for k in ("缓存", "cache")):
        return "caching"
    if any(k in t for k in ("排序", "sort")):
        return "ordering"
    return "behavior"


def _observable(kind):
    return {
        "dedup": "重复输入被折叠或跳过，输出计数与副作用次数可观测减少",
        "validation": "非法输入被明确拒绝并返回可区分错误结果，合法输入结果不变",
        "error_handling": "异常路径返回明确错误契约而非静默失败，调用方可观测异常类型或状态",
        "caching": "相同输入重复调用命中缓存，底层计算调用次数可观测下降",
        "ordering": "输出顺序按确定规则排列，相同输入多次调用顺序一致",
        "behavior": "目标函数对特定输入返回可区分的新输出或状态变化",
    }[kind]


def _is_init(target):
    return str(target or "").replace("\\", "/").endswith("__init__.py")


def _target_name(intent):
    for key in ("target_symbol", "symbol", "function", "target_function", "function_name"):
        if intent.get(key):
            return str(intent[key])
    target = str(intent.get("target", intent.get("file", "")))
    return target.split("::")[-1] if "::" in target else ""


def _file_name(intent):
    for key in ("target_file", "file", "path"):
        if intent.get(key):
            return str(intent[key])
    target = str(intent.get("target", ""))
    return target.split("::")[0] if "::" in target else target


def _clean_avoid(intent):
    avoid = intent.get("avoid_signatures", [])
    if not isinstance(avoid, list):
        return []
    return [x for x in avoid if isinstance(x, str) and x and not any(k in x.lower() for k in ("ledger", "signature_id", "count", "timestamp", "账本"))]


def _rewrite(item, symbols, blocked):
    intent = copy.deepcopy(item)
    file_name = _file_name(intent)
    if _is_init(file_name):
        return None
    candidates = [n for n, m in symbols.items() if not m["placeholder"] and n not in PLACEHOLDERS and f"{file_name}::{n}" not in blocked and n not in blocked]
    old_target = _target_name(intent)
    if old_target in symbols and not symbols[old_target]["placeholder"] and old_target not in PLACEHOLDERS and old_target not in blocked and f"{file_name}::{old_target}" not in blocked:
        chosen = old_target
    elif candidates:
        chosen = sorted(candidates, key=lambda n: symbols[n]["lineno"])[0]
    else:
        return None
    text = " ".join(str(intent.get(k, "")) for k in ("intent", "description", "expected_diff", "change_type", "title"))
    kind = _kind(text)
    if _kind(intent.get("expected_diff")) != kind and kind != "behavior":
        pass
    expected_kind = _kind(intent.get("expected_diff"))
    if expected_kind != "behavior" and expected_kind != kind:
        kind = expected_kind if _kind(intent.get("intent")) == "behavior" else kind
    if "dedup" in str(intent.get("name", "")).lower() and kind == "validation":
        kind = "dedup"
    observable = _observable(kind)
    intent["target_file"] = file_name
    intent["target_symbol"] = chosen
    intent["target"] = f"{file_name}::{chosen}" if file_name else chosen
    intent["change_type"] = kind
    intent["expected_diff"] = f"在 {chosen} 中实现{observable}的可执行代码分支，产生非注释非格式净代码差异"
    intent["observable_contract"] = {"symbol": chosen, "change_type": kind, "observable_behavior": observable, "acceptance": f"针对 {chosen} 构造区分性输入，断言{observable}"}
    intent["avoid_signatures"] = _clean_avoid(intent)
    intent["reconciled"] = True
    return intent


def run(intents: list[dict], source_contexts: dict[str, str], blocked_targets: set[str] | None = None) -> dict:
    blocked = set(blocked_targets or set())
    contexts = source_contexts if isinstance(source_contexts, dict) else {}
    parsed = {path: _symbols(src) for path, src in contexts.items()}
    executable, decisions = [], []
    for raw in intents if isinstance(intents, list) else []:
        if not isinstance(raw, dict):
            decisions.append({"decision": "drop", "reason": "invalid_intent", "intent": copy.deepcopy(raw)})
            continue
        file_name = _file_name(raw)
        symbols = parsed.get(file_name, {})
        if not symbols:
            for path, value in parsed.items():
                if file_name and (file_name.endswith(path) or path.endswith(file_name)):
                    symbols, file_name = value, path
                    break
        if _is_init(file_name):
            decisions.append({"decision": "switch_target", "reason": "package_init_not_modifiable", "original_target": file_name})
            continue
        old_target = _target_name(raw)
        expected_kind = _kind(raw.get("expected_diff"))
        intent_kind = _kind(raw.get("intent", raw.get("description", "")))
        mismatch = expected_kind != "behavior" and intent_kind != "behavior" and expected_kind != intent_kind
        placeholder = old_target in PLACEHOLDERS or (old_target in symbols and symbols[old_target]["placeholder"]) or not old_target
        if mismatch or placeholder:
            rewritten = _rewrite(raw, symbols, blocked)
            if rewritten:
                executable.append(rewritten)
                decisions.append({"decision": "rewrite", "reason": "contract_mismatch" if mismatch else "placeholder_or_missing_symbol", "target": rewritten["target"]})
            else:
                decisions.append({"decision": "switch_target", "reason": "no_valid_non_placeholder_symbol", "original_target": raw.get("target", file_name)})
            continue
        if old_target not in symbols or old_target in blocked or f"{file_name}::{old_target}" in blocked:
            decisions.append({"decision": "switch_target", "reason": "target_missing_or_blocked", "original_target": raw.get("target", old_target)})
            continue
        cleaned = copy.deepcopy(raw)
        cleaned["avoid_signatures"] = _clean_avoid(cleaned)
        kind = _kind(cleaned.get("expected_diff")) if _kind(cleaned.get("expected_diff")) != "behavior" else intent_kind
        observable = _observable(kind)
        cleaned["change_type"] = kind
        cleaned["expected_diff"] = f"在 {old_target} 中实现{observable}的可执行代码分支，产生非注释非格式净代码差异"
        cleaned["observable_contract"] = {"symbol": old_target, "change_type": kind, "observable_behavior": observable, "acceptance": f"针对 {old_target} 构造区分性输入，断言{observable}"}
        executable.append(cleaned)
        decisions.append({"decision": "keep", "reason": "contract_aligned", "target": cleaned.get("target", old_target)})
    return {"executable_intents": executable, "intents": executable, "decisions": decisions, "rejected": [d for d in decisions if d["decision"] != "keep"]}
