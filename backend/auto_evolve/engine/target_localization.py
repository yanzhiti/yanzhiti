"""Deterministic target localization for the self-evolution loop.

2026-12-30 效率根因修复（10h 实测：341 条归档中 293 条 no_py_target_files、
87 次外科式编辑 0 次通过）：

1. 模拟/外部工具级弱点（send_email / parse_json / search_documents / fetch_webpage）
   没有 .py 目标，下游 ``evaluate_source_machine_gate`` 必然以
   ``no_py_target_files`` 拒绝，却仍消耗完整的 LLM 验证/独立评审/归档预算。
   本模块在提议阶段做确定性的「能否产生 .py 净 diff」快筛，并把工具目标
   映射为真实可修改的引擎源码文件，供代码进化通道做定向定位
   （Agentless 式 file→symbol 定位，而非让模型全仓盲扫）。

2. 外科式编辑高频失败于臆造 ``self.<attr>``（门3.8）与调用参数个数不符
   （契约漂移）。本模块从 AST 抽取类内已存在的 self 成员与方法位置参数
   个数，注入生成端 prompt 做 grounding（SWE-agent ACI 思路）。

纯函数、无副作用、无 I/O，便于单测与变异验证。
"""
from __future__ import annotations

import ast
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

# 工具/外部服务目标 → 真实承载其错误处理与凭据/重试逻辑的引擎源码。
# 仅作为「定位提示」与快筛依据，不替代机器门禁的任何验收门槛。
TOOL_CODE_MAP: dict[str, str] = {
    "send_email": "auto_evolve/engine/credential_manager.py",
    "smtp": "auto_evolve/engine/credential_manager.py",
    "email_delivery_auth": "auto_evolve/engine/credential_manager.py",
    "parse_json": "auto_evolve/engine/json_parser.py",
    "json": "auto_evolve/engine/json_parser.py",
    "search_documents": "auto_evolve/engine/retry_policy.py",
    "fetch_webpage": "auto_evolve/engine/retry_policy.py",
    "http": "auto_evolve/engine/retry_policy.py",
    "retry": "auto_evolve/engine/retry_policy.py",
}

# 明确的非代码动作：即便带上工具目标，也不可能产生 .py 净 diff。
NON_CODE_ACTIONS = frozenset({
    "add_retry_rule", "enhance_observation", "update_config", "update_prompt",
})
CODE_ACTIONS = frozenset({
    "improve_own_code", "modify_source", "modify_source_diff", "surgical_code_edit",
})
BUILTIN_STATE_TARGETS = frozenset({"skill", "self_heal_candidate"})
BUILTIN_STATE_PREFIXES = ("pseudo_program:", "paw_to_source:")


def is_builtin_state_target(target: str) -> bool:
    """内置状态类目标不走源码机器四件套，不能按 no_py_target_files 快筛。"""
    t = str(target or "").strip()
    return t in BUILTIN_STATE_TARGETS or t.startswith(BUILTIN_STATE_PREFIXES)


def normalize_tool_key(target: str) -> str:
    """从任意目标描述里提取稳定的工具/服务 key（小写、去修饰）。"""
    raw = str(target or "").strip().lower()
    if not raw:
        return ""
    # 多目标 "search_documents, fetch_webpage" 取首个可识别工具
    head = re.split(r"[,，/()（）\s]+", raw)[0]
    if not head:
        return ""
    for key in sorted(TOOL_CODE_MAP, key=len, reverse=True):
        if head == key or head.startswith(key + "_") or key in head:
            return key
    return head


def localize_code_target(target: str, allowed_files: Iterable[str] | None = None) -> str | None:
    """把工具目标映射到真实存在的 .py 源码文件；已是 .py 目标则原样返回。

    ``allowed_files`` 传入自修改白名单时，只返回名单内的文件，避免把定位
    指向红线文件（如 rsi_loop.py / fitness_judge.py）。
    """
    allowed = set(allowed_files) if allowed_files is not None else None
    t = str(target or "").strip().replace("\\", "/")
    if t.endswith(".py"):
        return t if allowed is None or t in allowed else None
    key = normalize_tool_key(t)
    mapped = TOOL_CODE_MAP.get(key)
    if mapped is None:
        return None
    return mapped if allowed is None or mapped in allowed else None


def can_produce_py_diff(
    target: str,
    action_types: Iterable[str] | None = None,
    allowed_files: Iterable[str] | None = None,
) -> bool:
    """确定性快筛：该候选是否有可能通过源码机器门（关2 需要 .py 净 diff）。

    - 内置状态类目标（skill / self_heal_candidate / pseudo_program: ...）放行；
    - 明确的代码动作（modify_source* / improve_own_code）放行；
    - 目标是白名单内 .py 文件放行；
    - 纯外部工具目标 + 非代码动作（add_retry_rule 等）→ False，
      这类候选在 10h 实测中 293/293 被 ``no_py_target_files`` 拒绝。
    """
    t = str(target or "").strip()
    if is_builtin_state_target(t):
        return True
    acts = [str(a or "").strip() for a in (action_types or [])]
    if any(a in CODE_ACTIONS for a in acts):
        return True
    allowed = set(allowed_files) if allowed_files is not None else None
    if t.endswith(".py"):
        return allowed is None or t in allowed
    # 外部工具/服务目标（非 .py）且无显式代码动作 → 机器门关2 必然 no_py_target_files
    # 10h 实测 293/293 全拒，故确定性短路；定位结果另供代码进化通道使用。
    return False


def format_localization_hint(tool_target: str, py_file: str) -> str:
    """给代码进化通道的定向提示（定位 → 最小修复，禁止全仓大改）。"""
    return (
        f"针对观测到的失败目标 {tool_target}，已定位到真实源码 {py_file}；"
        f"优先阅读该文件中与之相关的函数，只做最小必要修复（尽量 ≤10 行净改动），"
        "保留现有公开签名、既有分支与副作用，不要新增未被调用的成员，"
        "也不要改写无关代码。"
    )


def extract_class_grounding(content: str) -> dict[str, dict[str, Any]]:
    """用 AST 抽取每个类已存在的 self 成员与方法位置参数个数。

    用于提示词 grounding，解决「臆造 self._record_applied」与「调用形参数
    不符」两类高频源码门拒。语法非法时返回空 dict，不抛异常。
    """
    try:
        tree = ast.parse(content or "")
    except (SyntaxError, ValueError, TypeError):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        attrs: set[str] = set()
        arities: dict[str, int] = {}
        for item in node.body:
            if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            args = item.args
            positional = len(args.posonlyargs) + len(args.args)  # 已含 self/cls
            if hasattr(item, "args") and args.vararg:
                positional = -1  # 可变参数，不做个数约束
            arities[item.name] = positional
            for sub in ast.walk(item):
                if isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                    if sub.value.id == "self":
                        attrs.add(sub.attr)
        out[node.name] = {
            "self_attrs": sorted(attrs),
            "method_arities": arities,
        }
    return out


# ---------------------------------------------------------------------------
# 2026-12-30 第二轮效率修复：失败记忆 + 真实代码缺陷证据选目标
#
# 第一轮复测（31min / 33 轮 / 25 次外科编辑）暴露：把模拟外部工具故障
# (search_documents/fetch_webpage) 固定映射到 retry_policy.py 后，25/25
# 全部挤在同一「已饱和文件」上，18 次 M-CLAIM-UNFULFILLED + 7 次
# M-HOLLOWING，通过率 0%。对齐 SWE-Exp（失败经验库）、Self-Evolving
# Coding Agents 综述（可执行制品证据：异常堆栈/编译诊断/静态检查）与
# CodeGrep（文件级假阳性比假阴性代价更高）：
#   1. 模拟外部工具故障不再驱动源码编辑；
#   2. 近期连续失败的文件进入冷却，禁止再次被选为目标；
#   3. 真实代码缺陷证据优先，无证据时按「失败最少 + 确定性轮换」探索。
# ---------------------------------------------------------------------------

_SATURATED_SOURCE_STRATEGIES = frozenset({"surgical_code_edit", "source_evolution", "modify_source"})


def _parse_ts(ts: str) -> float:
    try:
        s = str(ts or "").strip().replace("Z", "+00:00")
        return datetime.fromisoformat(s).timestamp() if s else 0.0
    except Exception:  # noqa: BLE001
        return 0.0


def _read_surgical_failures(ledger_path: str | Path, tail_lines: int = 400) -> list[tuple[str, float, str]]:
    """读取失败账本尾部源码编辑失败记录 → [(target, ts, category), ...]。"""
    try:
        p = Path(ledger_path)
        if not p.is_file():
            return []
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()[-tail_lines:]
    except OSError:
        return []
    out: list[tuple[str, float, str]] = []
    for line in lines:
        try:
            rec = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(rec, dict):
            continue
        tgt = str(rec.get("target") or "").replace("\\", "/")
        if not tgt.endswith(".py"):
            continue
        strat = str(rec.get("strategy") or "")
        action = str(rec.get("action") or "")
        if strat not in _SATURATED_SOURCE_STRATEGIES and action not in ("modify_source", "modify_source_diff"):
            continue
        out.append((tgt, _parse_ts(rec.get("ts", "")), str(rec.get("category") or "")))
    return out


def saturated_targets(
    ledger_path: str | Path,
    *,
    consecutive_limit: int = 3,
    window_sec: float = 1800.0,
    max_recent_failures: int = 5,
) -> dict[str, int]:
    """从失败账本识别饱和文件 → {file: 近期失败次数}。

    判定（任一命中即冷却）：
    - 最近 ``consecutive_limit`` 条源码编辑失败全指向同一文件，且首尾跨度
      ≤ ``window_sec``（多样性坍缩 / 已饱和文件的典型特征）；
    - ``window_sec`` 内同一文件失败 ≥ ``max_recent_failures`` 次。
    """
    rows = _read_surgical_failures(ledger_path)
    if not rows:
        return {}
    now = rows[-1][1] or datetime.now(timezone.utc).timestamp()
    recent = [(t, ts) for t, ts, _ in rows if ts >= now - window_sec]
    counts: dict[str, int] = {}
    for t, _ in recent:
        counts[t] = counts.get(t, 0) + 1
    out = {t: n for t, n in counts.items() if n >= max_recent_failures}
    tail = rows[-consecutive_limit:]
    if len(tail) >= consecutive_limit and len({t for t, _, _ in tail}) == 1:
        t = tail[0][0]
        span = tail[-1][1] - tail[0][1]
        if tail[0][1] > 0 and tail[-1][1] > 0 and span <= window_sec:
            out[t] = max(out.get(t, 0), len(tail))
    # 持久死路记忆：连续 ≥2 次「无有效产出」(empty_output) 的同一文件不受
    # window_sec 限制。实测 14-21min/次失败，远超 30min 窗口，若不跨窗口
    # 记忆，同一文件会被无限重试（__init__.py 8/8、agent_dev.py 2/2 空产出）。
    last_t, _, last_cat = rows[-1]
    if last_cat == "empty_output":
        n = 0
        for t, _, cat in reversed(rows):
            if cat == "empty_output" and t == last_t:
                n += 1
            else:
                break
        if n >= 2:
            out[last_t] = max(out.get(last_t, 0), n)
    return out


def extract_py_targets_from_logs(
    log_paths: Iterable[str | Path],
    allowed_files: Iterable[str],
    *,
    tail_lines: int = 1200,
) -> dict[str, str]:
    """从真实运行日志（异常堆栈 / 静态检查 / ERROR）提取源码缺陷证据。

    只采信白名单内真实存在的 .py 文件路径；返回 {file: 证据摘要}。
    """
    allowed = set(allowed_files)
    pat_py = re.compile(r"(auto_evolve/engine/[A-Za-z0-9_]+\.py)")
    pat_win = re.compile(r"engine\\([A-Za-z0-9_]+\.py)")
    hits: dict[str, tuple[int, str]] = {}
    for p in log_paths or []:
        try:
            path = Path(p)
            if not path.is_file():
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-tail_lines:]
        except OSError:
            continue
        for line in lines:
            has_py = "auto_evolve/engine/" in line or "engine\\" in line
            # 只采信可执行制品证据（异常堆栈 / ERROR / 静态检查失败）；
            # 排除 [误差前沿] 等 INFO 指导文本，避免「坏记忆」把目标钉死。
            is_info_noise = " INFO:" in line and "静态检查失败" not in line
            is_error_ctx = any(k in line for k in (
                "Traceback", "ERROR", "Exception", "代码静态检查失败",
            )) or line.lstrip().startswith(('File "', "File '"))
            if not (has_py and is_error_ctx) or is_info_noise:
                continue
            found: list[str] = []
            for m in pat_py.findall(line):
                found.append(m.replace("\\", "/"))
            for m in pat_win.findall(line):
                found.append(f"auto_evolve/engine/{m}")
            for f in set(found):
                key = f.replace("\\", "/")
                if key not in allowed:
                    continue
                n, prev = hits.get(key, (0, ""))
                hits[key] = (n + 1, prev or line.strip()[:160])
    return {f: ev for f, (_, ev) in sorted(hits.items(), key=lambda kv: -kv[1][0])}


def filter_protected_targets(files: Iterable[str]) -> list[str]:
    """排除宪法/红线保护文件（MetaEvolutionGate.CONSTITUTION_FILES）。

    这些文件被元进化门硬拒（M-CONSTITUTION），选为目标只会白烧整轮算力与配额。
    导入失败时 fail-open（不过滤），不阻断正常目标选择。
    """
    items = [str(f) for f in (files or [])]
    try:
        from .meta_evolution_gate import MetaEvolutionGate
        protected = MetaEvolutionGate.CONSTITUTION_FILES
    except Exception:  # noqa: BLE001
        return items
    out: list[str] = []
    for f in items:
        rel = f.replace("\\", "/").lstrip("./")
        if rel in protected:
            continue
        out.append(f)
    return out


def select_code_target(
    allowed_files: Iterable[str],
    *,
    data_dir: str | Path | None = None,
    ledger_path: str | Path | None = None,
    log_paths: Iterable[str | Path] | None = None,
    round_num: int = 0,
    consecutive_limit: int = 3,
    window_sec: float = 1800.0,
) -> tuple[str | None, str]:
    """按「冷却过滤 → 真实缺陷证据 → 失败最少 + 确定性轮换」选源码目标。

    返回 (目标 .py 相对路径或 None, 证据说明)。所有候选饱和时返回
    (None, reason)，让调用方跳过本轮编辑而不是硬塞已饱和文件空转。
    """
    raw_allowed = sorted({str(f).replace("\\", "/") for f in (allowed_files or [])})
    if not raw_allowed:
        return None, "no_allowed_files"
    allowed = filter_protected_targets(raw_allowed)
    if not allowed:
        return None, f"all_candidates_protected({len(raw_allowed)})"
    if ledger_path is None and data_dir is not None:
        ledger_path = Path(data_dir) / "evolution_failure_ledger.jsonl"
    sat = saturated_targets(
        ledger_path, consecutive_limit=consecutive_limit, window_sec=window_sec,
    ) if ledger_path is not None else {}
    candidates = [f for f in allowed if f not in sat]
    if not candidates:
        return None, f"all_candidates_saturated({len(sat)})"
    rows = _read_surgical_failures(ledger_path) if ledger_path is not None else []
    fail_counts: dict[str, int] = {}
    for t, _, _ in rows:
        fail_counts[t] = fail_counts.get(t, 0) + 1
    evidence = extract_py_targets_from_logs(log_paths, candidates) if log_paths else {}
    if evidence:
        # 在 Top 3 真实证据目标间轮换，避免再次收敛到单一文件
        ev_targets = list(evidence)[:3]
        target = ev_targets[abs(int(round_num)) % len(ev_targets)]
        return target, f"真实代码缺陷证据({len(evidence)}个候选轮换): {evidence[target]}"
    min_fail = min(fail_counts.get(f, 0) for f in candidates)
    least = [f for f in candidates if fail_counts.get(f, 0) == min_fail]
    # 互质步长做确定性跳步，避免按文件名排序连续扫同一字母段
    target = least[(abs(int(round_num)) * 37) % len(least)]
    return target, f"低失败轮换探索(历史失败={min_fail}, 冷却={len(sat)})"


def format_target_hint(py_file: str, evidence: str) -> str:
    """生成不钉死函数、基于证据的最小修复 hint。"""
    return (
        f"真实代码缺陷证据指向 {py_file}（{evidence[:180]}）。"
        "请只针对该文件中与证据直接相关的缺陷做最小必要修复（尽量 ≤10 行净改动），"
        "保留现有公开签名、既有分支与副作用，不要新增未被调用的成员，"
        "也不要改写无关代码。"
    )
