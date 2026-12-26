NAME = "diff_intent_synthesizer"
CAPABILITY = "把门拒原因、失败签名账本与目标文件上下文转化为非平凡、带明确代码差异意图的候选变更任务规格，避免重复产出琐碎或无净代码差异的提案"

def _norm(value):
    return str(value or "").strip().lower()

def _blocked_tokens(failure_signatures):
    tokens = set()
    for item in failure_signatures or []:
        if isinstance(item, dict):
            status = _norm(item.get("status") or item.get("state"))
            blocked = item.get("blocked", False)
            if not (blocked is True or status in ("blocked", "封锁", "banned")):
                continue
            for key in ("signature", "id", "name", "target", "file", "path", "pattern", "kind"):
                if item.get(key):
                    tokens.add(_norm(item[key]))
        elif item:
            tokens.add(_norm(item))
    return {t for t in tokens if t}

def _is_trivial(text):
    t = _norm(text)
    keys = ("trivial_or_no_net_code_diff", "no_net_code_diff", "no-op", "noop", "comment_only", "format_only", "whitespace")
    return any(k in t for k in keys)

def _target_info(raw):
    if isinstance(raw, str):
        return {"path": raw.strip(), "symbols": [], "context": "", "raw": raw}
    if not isinstance(raw, dict):
        return {"path": "", "symbols": [], "context": "", "raw": raw}
    path = str(raw.get("path") or raw.get("file") or raw.get("target") or raw.get("filename") or "").strip()
    syms = raw.get("symbols") or raw.get("functions") or raw.get("entrypoints") or []
    if isinstance(syms, str):
        syms = [syms]
    symbols = [str(s).strip() for s in syms if str(s).strip()][:3] if isinstance(syms, list) else []
    ctx = str(raw.get("context") or raw.get("snippet") or raw.get("summary") or raw.get("content") or "")
    return {"path": path, "symbols": symbols, "context": ctx, "raw": raw}

def _is_blocked(info, tokens, failure_signatures):
    path = _norm(info["path"])
    raw_text = _norm(str(info["raw"]))
    for item in failure_signatures or []:
        if isinstance(item, dict) and (item.get("blocked") is True or _norm(item.get("status")) == "blocked"):
            tpath = _norm(item.get("path") or item.get("file") or item.get("target"))
            if tpath and (tpath == path or tpath in path):
                return True
    for tok in tokens:
        if tok and (tok == path or (len(tok) > 3 and (tok in path or tok in raw_text))):
            return True
    return False

def _high_trivial(rejection_summary):
    if not isinstance(rejection_summary, dict):
        return False
    reasons = rejection_summary.get("reasons") or rejection_summary.get("reason_counts") or rejection_summary.get("counts") or rejection_summary
    if not isinstance(reasons, dict):
        return False
    total = sum(v for v in reasons.values() if isinstance(v, (int, float)) and v > 0)
    triv = sum(v for k, v in reasons.items() if _is_trivial(k) and isinstance(v, (int, float)))
    return total > 0 and triv / total >= 0.5

def run(rejection_summary: dict, failure_signatures: list, candidate_targets: list, max_tasks: int = 5) -> list:
    try:
        limit = max(0, int(max_tasks))
    except Exception:
        limit = 5
    if limit == 0 or not isinstance(candidate_targets, list):
        return []
    tokens = _blocked_tokens(failure_signatures)
    trivial_heavy = _high_trivial(rejection_summary)
    tasks, seen = [], set()
    templates = [
        ("input_guard", "在 {p} 的 {s} 入口补充显式参数校验与异常分支，返回明确错误结果而非静默继续。"),
        ("branch_logic", "为 {p} 的 {s} 增加空值与边界条件分支处理，并返回可区分的结构化结果。"),
        ("dedup_helper", "在 {p} 提取 {s} 的重复处理逻辑为带类型标注的辅助函数并替换原重复代码块。"),
        ("error_path", "在 {p} 的 {s} 中补充异常捕获与失败状态传播分支，消除裸 except 或静默吞错。"),
    ]
    for raw in candidate_targets:
        info = _target_info(raw)
        path = info["path"]
        if not path or _is_blocked(info, tokens, failure_signatures):
            continue
        ctx = _norm(info["context"])
        if "no_net_diff_only" in ctx or "only_trivial" in ctx:
            continue
        sym = info["symbols"][0] if info["symbols"] else "主处理函数"
        for idx, (kind, tmpl) in enumerate(templates):
            if len(tasks) >= limit:
                return tasks
            key = (path, kind)
            if key in seen:
                continue
            sig = f"{path}:{kind}:{sym}"
            if any(_norm(sig) in tok or tok in _norm(sig) for tok in tokens if len(tok) > 4):
                continue
            seen.add(key)
            intent = tmpl.format(p=path, s=sym)
            if trivial_heavy and idx == 0:
                intent += " 禁止仅改注释、格式或重命名，必须产生可执行语句净增。"
            tasks.append({
                "target": path,
                "file": path,
                "kind": kind,
                "signature": sig,
                "intent": intent,
                "expected_diff": f"{path} 中 {sym} 新增可执行校验分支与对应错误返回语句，AST 函数体语句数增加且非仅注释/格式变化。",
                "non_trivial": True,
                "avoid_signatures": sorted(tokens)[:10],
            })
            if len(tasks) >= limit:
                return tasks
    return tasks
