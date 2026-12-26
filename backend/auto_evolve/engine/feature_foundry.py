# -*- coding: utf-8 -*-
"""Feature Foundry —— 让自进化系统「自我造功能」的最小可控闭环。

灵感来源（2026-12-25 联网调研）：
  * DGM (ICLR 2026, Sakana AI)：读自己的评估日志 → 诊断下一项该发明的能力 →
    独立实现 → 实证验收 → 归档；本仓 `feature_proposal.py` 即这一步。
  * TeSearch (arXiv:2610.15964) / TestEvo-Bench (arXiv:2607.02469)：
    仓库自带测试对行为变更太稀疏，**为新增行为配套可执行测试**才能把改进信号
    变密；且新测试必须「新代码通过、旧代码失败」。
  * Voyager (MineDojo)：可执行代码技能库 + 描述检索复用；本仓
    `feature_registry.py` 即这一步。

P0 修复（2026-12-25）：
  1. 契约先行：先生成纯 JSON `cases`（确定性输入/期望），再单独生成实现；
     验收断言由契约机械生成到临时探针，LLM 不再写断言、不能靠改断言变绿。
  2. 差分门：adoption 前临时移出模块 → 测试必须失败；放回 → 必须通过。
  3. 启动一致性清理：`sweep_orphans()` 把账本外的成对孤儿子文件移入
     `features/_quarantine/`；修复 `re.compile(...)` 被误杀。
  4. 用例级失败反馈：解析 pytest FAILED 的 nodeid + 断言行回灌。
  5. 接线门：adopted 能力带 `wired/consumer` 记账，`check_wiring()` 检测生产引用。

安全边界（不拆任何护栏，只开受控创新空间）：
  - 只允许**新建** `features/feat_<name>.py`（契约路径下验收探针为临时文件）。
  - 静态安全扫描：禁子进程/网络/动态执行/任意文件写。
  - 三层验证：AST + 静态扫描 → 契约探针/独立 pytest → 差分门 → 真 fitness。
  - 任何一层失败 → 回滚，失败原因写进 foundry 账本回灌。
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import io
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yzt.engine.feature_foundry")

ROOT = Path(__file__).resolve().parents[2]
FEATURE_DIR = ROOT / "auto_evolve" / "engine" / "features"
TEST_DIR = ROOT / "tests" / "unit" / "evolved_features"
LEDGER = ROOT / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
QUARANTINE_DIR = FEATURE_DIR / "_quarantine"
PROBE_DIR = ROOT

# P1-A/P3-A：unwired 达阈值后自动投递接线任务（只投递，不自动改代码）。
# P3-A：adopted 能力的接线观察窗收紧为 5 轮；窗口到期（age > 5）的紧接下一轮必须入队。
WIRING_UNWIRED_THRESHOLD = 3
WIRING_ROUNDS_THRESHOLD = 5

# P4-F：selfcheck 失败回灌后的最大尝试轮数（含首轮生成；预算护栏仍逐次生效）。
_MAX_SELFCHECK_REWRITE_ROUNDS = 3

# 裸 compile/exec/eval 用 AST 判定；这里的正则不再包含 compile（修复 re.compile 误杀）。
FORBIDDEN = re.compile(
    r"\b(subprocess|os\.system|os\.popen|eval|exec|__import__|"
    r"socket|urllib|requests|ctypes|pickle|marshal|shutil\.rmtree)\s*\(",
    re.I,
)
_BARE_EXEC_NAMES = frozenset({"compile", "exec", "eval", "__import__"})
FORBIDDEN_IMPORTS = frozenset({
    "subprocess", "socket", "urllib", "urllib3", "requests", "httpx",
    "ctypes", "pickle", "marshal", "shutil", "importlib", "pty", "signal",
})

# 差分门：进程内串行化 + 每次使用独立 pid/随机隔离目录，避免 daemon 并发
# sweep_orphans 或另一个 foundry 线程在「移出/放回」窗口里抢到同一文件。
_DIFF_LOCK = threading.Lock()

__all__ = [
    "static_check", "run_once", "enabled", "FOUNDRY_EVERY",
    "sweep_orphans", "check_wiring", "parse_pytest_failures",
    "ensure_seed_records",
]


def enabled() -> bool:
    return os.environ.get("YZT_FEATURE_FOUNDRY", "1").strip().lower() not in ("0", "false", "no")


def FOUNDRY_EVERY() -> int:
    try:
        return max(1, int(os.environ.get("YZT_FEATURE_FOUNDRY_EVERY", "12")))
    except ValueError:
        return 12


def _contract_enabled() -> bool:
    return os.environ.get("YZT_FEATURE_FOUNDRY_CONTRACT", "1").strip().lower() not in ("0", "false", "no")


_FENCE_OPEN = re.compile(
    r"^\s*(?P<ticks>`{3,})[ \t]*(?P<lang>[A-Za-z0-9_+\-.]*)[ \t]*(?P<extra>.*)$")
_FENCE_CLOSE = re.compile(r"^\s*(?P<ticks>`{3,})\s*$")
_SECTION_HEAD = re.compile(r"(?m)^\s*#{2,4}\s*(feature|test)\s*:?\s*$", re.I)


def _fenced_blocks(text: str) -> List[tuple[str, str]]:
    """按行扫描代码围栏，返回 [(lang, content)]。

    兼容真实模型输出里的边界：BOM、围栏前解释/空行、CRLF、四个及以上反引号、
    language tag 后带空格或属性、以及**只有开栏没有闭栏**（被 max_tokens 截断）
    —— 后者兜底取到文本末尾，不能再返回 0 个块。
    """
    raw = (text or "").lstrip("\ufeff")
    lines = raw.splitlines()
    blocks: List[tuple[str, str]] = []
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if not m:
            i += 1
            continue
        open_ticks = len(m.group("ticks"))
        lang = m.group("lang").lower()
        j = i + 1
        while j < len(lines):
            cm = _FENCE_CLOSE.match(lines[j])
            if cm and len(cm.group("ticks")) >= open_ticks:
                break
            j += 1
        if j < len(lines):
            content = "\n".join(lines[i + 1:j])
            blocks.append((lang, content))
            i = j + 1
        else:
            # 截断输出：开栏后一直到文件尾都是代码内容。
            content = "\n".join(lines[i + 1:]).rstrip()
            blocks.append((lang, content))
            break
    return blocks


def _labeled_sections(text: str) -> Dict[str, str]:
    """把回复按 ### feature / ### test 标题切成两段（支持外层再套一层围栏）。"""
    heads = list(_SECTION_HEAD.finditer(text or ""))
    out: Dict[str, str] = {}
    for idx, m in enumerate(heads):
        kind = m.group(1).lower()
        start = m.end()
        end = heads[idx + 1].start() if idx + 1 < len(heads) else len(text or "")
        out.setdefault(kind, (text or "")[start:end])
    return out


def _looks_like_feature(code: str) -> bool:
    return bool(re.search(r"(?m)^\s*NAME\s*=", code)) and bool(
        re.search(r"(?m)^\s*def\s+run\s*\(", code))


def _looks_like_test(code: str) -> bool:
    if re.search(r"(?m)^\s*def\s+test_", code):
        return True
    if "feature_registry" in code and ("call(" in code or "get_feature(" in code):
        return True
    return bool(re.search(r"(?m)^\s*import\s+pytest", code))


def _parses_python(code: str) -> bool:
    try:
        ast.parse(code or "")
        return True
    except SyntaxError:
        return False


def _is_jsonish(code: str) -> bool:
    s = (code or "").strip()
    if not s or s[0] not in "[{":
        return False
    try:
        json.loads(s)
        return True
    except (ValueError, TypeError):
        return True if s[0] in "[{" else False


def _score_block(code: str, kind: str) -> int:
    score = 0
    if _parses_python(code):
        score += 100
    if _is_jsonish(code):
        score -= 200
    if kind == "feature":
        if _looks_like_feature(code):
            score += 60
    else:
        if _looks_like_test(code):
            score += 60
    return score


def _best_in_section(section: str, kind: str) -> str:
    blocks = [c for _, c in _fenced_blocks(section)]
    candidates = blocks or [section]
    best, best_score = "", 0
    for code in candidates:
        scored = _score_block(code, kind)
        if kind == "test" and _looks_like_feature(code) and not _looks_like_test(code):
            scored -= 80
        if kind == "feature" and _looks_like_test(code) and not _looks_like_feature(code):
            scored -= 80
        if scored > best_score:
            best, best_score = code.strip(), scored
    return best if best_score > 0 else ""


def _reply_has_unclosed_fence(text: str) -> bool:
    """回复里是否有只开不闭的代码围栏（典型 max_tokens 截断信号）。"""
    raw = (text or "").lstrip("\ufeff")
    open_ticks = 0
    for line in raw.splitlines():
        if open_ticks == 0:
            m = _FENCE_OPEN.match(line)
            if m:
                open_ticks = len(m.group("ticks"))
            continue
        cm = _FENCE_CLOSE.match(line)
        if cm and len(cm.group("ticks")) >= open_ticks:
            open_ticks = 0
    return open_ticks > 0


def _delimiter_balance(code: str) -> str:
    """扫描括号/引号是否闭合；返回截断类型，空串表示平衡。"""
    stack: List[str] = []
    i = 0
    n = len(code or "")
    in_str: Optional[str] = None
    pairs = {")": "(", "]": "[", "}": "{"}
    while i < n:
        ch = code[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if code.startswith(in_str, i):
                i += len(in_str)
                in_str = None
                continue
            if len(in_str) == 1 and ch == "\n":
                return "unclosed_string"
            i += 1
            continue
        if ch == "#":
            j = code.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if code.startswith('"""', i) or code.startswith("'''", i):
            in_str = code[i:i + 3]
            i += 3
            continue
        if ch in ("'", '"'):
            in_str = ch
            i += 1
            continue
        if ch in "([{":
            stack.append(ch)
            i += 1
            continue
        if ch in ")]}":
            if not stack or stack[-1] != pairs[ch]:
                return "unmatched_close"
            stack.pop()
            i += 1
            continue
        i += 1
    if in_str:
        return "unclosed_string"
    if stack:
        return "unclosed_bracket"
    return ""


def _detect_impl_truncation(reply: str, code: str) -> str:
    """强截断证据：未闭合围栏、未闭合括号/字符串、缺失 run 入口且语法不完整。"""
    reasons: List[str] = []
    if _reply_has_unclosed_fence(reply):
        reasons.append("unclosed_fence")
    if code:
        bal = _delimiter_balance(code)
        if bal:
            reasons.append(bal)
        if (not _parses_python(code)) and reasons:
            reasons.append("incomplete_python")
    return ",".join(reasons)


def _syntax_looks_truncated(why: str) -> bool:
    """语法错误是否具有被 max_tokens 截断的特征（而非普通笔误）。"""
    if not why.startswith("语法错误"):
        return True
    return any(k in why for k in (
        "was never closed", "unterminated", "unexpected EOF", "EOF while",
        "expected an indented block", "unexpected character after line continuation"))


def _extraction_diagnostic(text: str) -> str:
    blocks = _fenced_blocks(text)
    langs = [lang for lang, _ in blocks]
    feat_like = sum(1 for _, c in blocks if _looks_like_feature(c))
    test_like = sum(1 for _, c in blocks if _looks_like_test(c))
    first_line = ""
    for line in (text or "").splitlines():
        if line.strip():
            first_line = line.strip()[:100]
            break
    payloads = _scan_json_payloads((text or "").lstrip("\ufeff"))
    contract_like = sum(
        1 for obj in payloads if _contract_payload_cases_and_rubric(obj)[0] is not None)
    return (f"blocks={len(blocks)} langs={langs} feature_like={feat_like} "
            f"test_like={test_like} json_payloads={len(payloads)} "
            f"contract_like={contract_like} head={first_line!r}")


def _extract_code(text: str) -> str:
    """从混合回复里挑「实现模块」代码块：按内容特征选取，不按围栏顺序。"""
    sections = _labeled_sections(text)
    if "feature" in sections:
        code = _best_in_section(sections["feature"], "feature")
        if code:
            return code
    blocks = [c for _, c in _fenced_blocks(text)]
    feature_candidates = [c for c in blocks if _looks_like_feature(c) and not _is_jsonish(c)]
    if feature_candidates:
        return max(feature_candidates, key=lambda c: _score_block(c, "feature")).strip()
    parseable = [c for c in blocks if _parses_python(c) and not _is_jsonish(c)]
    if len(parseable) == 1:
        return parseable[0].strip()
    return ""


_LOCAL_IMPORT_ROOTS = frozenset({"auto_evolve", "core", "dual_model_gateway"})


def _local_module_info(module: str) -> Dict[str, Any]:
    """解析本地项目模块的顶层可导出符号与子模块名（纯只读 AST，不执行被检代码）。"""
    parts = module.split(".")
    module_path = ROOT.joinpath(*parts)
    py_file = module_path.with_suffix(".py")
    pkg_init = module_path / "__init__.py"
    target = py_file if py_file.is_file() else (pkg_init if pkg_init.is_file() else None)
    if target is None:
        # 尚未落盘的新能力模块（feature 文件在 test 静态检查后才写入）不误杀。
        if module.startswith("auto_evolve.engine.features.feat_"):
            return {"exists": True, "symbols": None, "submodules": set(),
                    "unmaterialized": True}
        return {"exists": False, "symbols": set(), "submodules": set(),
                "unmaterialized": False}
    try:
        source = target.read_text(encoding="utf-8-sig", errors="replace")
        tree = ast.parse(source)
    except Exception:  # noqa: BLE001
        return {"exists": True, "symbols": None, "submodules": set(),
                "unmaterialized": False}
    symbols = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.add(node.name)
        elif isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name):
                    symbols.add(tgt.id)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            symbols.add(node.target.id)
        elif isinstance(node, ast.Import):
            for a in node.names:
                symbols.add(a.asname or a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                if a.name != "*":
                    symbols.add(a.asname or a.name)
    submodules = set()
    if target.name == "__init__.py":
        try:
            for child in target.parent.iterdir():
                if child.is_file() and child.suffix == ".py" and child.name != "__init__.py":
                    submodules.add(child.stem)
                elif child.is_dir() and (child / "__init__.py").is_file():
                    submodules.add(child.name)
        except OSError:
            pass
    return {"exists": True, "symbols": symbols, "submodules": submodules,
            "unmaterialized": False}


def _check_local_import_symbols_tree(tree: ast.AST) -> tuple[bool, str]:
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        module = node.module
        if module.split(".")[0] not in _LOCAL_IMPORT_ROOTS:
            continue
        info = _local_module_info(module)
        if info["unmaterialized"] or info["symbols"] is None:
            continue
        if not info["exists"]:
            return False, f"导入模块不存在: from {module} import ...（本地模块路径不存在）"
        for alias in node.names:
            if alias.name == "*":
                continue
            if alias.name in info["symbols"] or alias.name in info["submodules"]:
                continue
            return False, (
                f"导入符号不存在: from {module} import {alias.name}"
                "（模块存在但未导出该符号，禁止凭空假设本地帮助函数）"
            )
    return True, ""


def check_local_import_symbols(code: str) -> tuple[bool, str]:
    """校验代码中 from <本地项目模块> import X 的模块/符号真实存在（纯 AST）。"""
    try:
        tree = ast.parse(code or "")
    except SyntaxError:
        return True, ""
    return _check_local_import_symbols_tree(tree)


def static_check(code: str, kind: str, require_consumer: bool = False) -> tuple[bool, str]:
    """AST + 危险调用静态扫描 + 本地导入符号存在性校验。

    ``re.compile(...)`` 任何形态都放行；裸 ``compile(`` / ``exec(`` / ``eval(`` 仍拒绝。
    """
    if not code or len(code) < 40:
        return False, "代码过短或为空"
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        lineno = int(exc.lineno or 0)
        offset = int(exc.offset or 0)
        src_lines = (code or "").splitlines()
        source = src_lines[lineno - 1][:200] if 1 <= lineno <= len(src_lines) else (code or "")[:200]
        return False, (f"语法错误: {exc.msg} (line {lineno}, offset {offset}): "
                       f"出错行原文={source!r}")
    import_ok, import_why = _check_local_import_symbols_tree(tree)
    if not import_ok:
        return False, import_why
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_IMPORTS:
                    return False, f"禁止导入 {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.split(".")[0] in FORBIDDEN_IMPORTS:
                return False, f"禁止导入 {node.module}"
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _BARE_EXEC_NAMES:
                return False, f"禁止危险调用: {func.id}(...)"
            seg = ast.get_source_segment(code, node) or ""
            if FORBIDDEN.search(seg):
                return False, f"禁止危险调用: {seg[:80]}"
    if kind == "feature":
        names = {
            n.targets[0].id for n in tree.body
            if isinstance(n, ast.Assign) and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
        }
        funcs = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
        if "NAME" not in names or "CAPABILITY" not in names or "run" not in funcs:
            return False, "能力模块必须导出 NAME / CAPABILITY / run"
        if require_consumer and "CONSUMER" not in names:
            return False, "能力模块必须导出 CONSUMER（接线门：说明哪个模块会消费它）"
    return True, ""


def _run_pytest(path: Path, timeout: int = 120) -> tuple[bool, str]:
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("YZT_"):
            del env[k]
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", str(path), "-q", "--no-header", "--tb=short"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, out[-4000:]
    except Exception as exc:  # noqa: BLE001
        return False, f"pytest 执行异常: {exc}"


def parse_pytest_failures(output: str, max_failures: int = 5) -> str:
    """从 pytest 输出提取每个 FAILED 用例的 nodeid + 断言/错误行（最多 5 条）。"""
    lines = (output or "").splitlines()
    nodeids: List[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("FAILED "):
            nodeids.append(s[len("FAILED "):].split(" - ", 1)[0].strip())
    nodeids = nodeids[:max_failures]
    asserts: List[str] = []
    for line in lines:
        s = line.strip()
        if s.startswith("E ") and len(s) > 2:
            asserts.append(s[2:].strip())
    if not nodeids and not asserts:
        return (output or "")[-1200:]
    parts: List[str] = []
    for i, nid in enumerate(nodeids):
        parts.append(f"- FAILED {nid}")
        if i < len(asserts):
            parts.append(f"  断言/错误: {asserts[i][:300]}")
    if not nodeids:
        for a in asserts[:max_failures]:
            parts.append(f"- 断言/错误: {a[:300]}")
    return "\n".join(parts)[:1800]


def _record_to(path: Path, entry: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FeatureFoundry] 账本写入失败: %s", exc)


_LEDGER_STATE = threading.local()


def _record(entry: Dict[str, Any]) -> None:
    _record_to(LEDGER, entry)
    if getattr(_LEDGER_STATE, "active", False):
        _LEDGER_STATE.written = True


def _read_ledger(ledger_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = Path(ledger_path) if ledger_path else LEDGER
    rows: List[Dict[str, Any]] = []
    if not path.is_file():
        return rows
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


# ---------------------------------------------------------------------------
# 契约先行
# ---------------------------------------------------------------------------

def _apply_harness_prompt_variant(prompt: str, target: str) -> str:
    """P5-B: append/prepend an approved harness variant only when explicitly enabled.

    Default (YZT_HARNESS_EVOLUTION != "1") returns prompt verbatim, so production
    behavior is unchanged. Any failure also falls back to the original prompt.
    """
    try:
        from . import harness_evolution as _he
        return _he.apply_prompt_variant(prompt, target)
    except Exception:  # noqa: BLE001
        return prompt

def _gen_contract_prompt(spec: Dict[str, Any]) -> str:
    base_prompt = f"""请为下面这项新能力设计**可执行验收契约**（纯 JSON，不要任何解释）。

## 能力规格
{json.dumps(spec, ensure_ascii=False, indent=1)}

## 输出格式（严格 JSON 对象）
{{"cases": [{{"args": [<位置参数...>], "expect": <确定性期望返回值>}}, ...], "behavior_rubric": ["<与实现无关的行为条款>", ...]}}

## 硬性要求
- 至少 2 个用例：1 个典型输入 + 1 个边界输入（空/极端值），总长度保持精简（≤ 1200 字符）。
- `behavior_rubric` 给出 3~5 条与实现无关的行为条款（只描述可观察行为、不变量、边界与
  确定性要求；不得出现类名/函数名/具体代码结构或实现步骤），验收测试与实现都必须遵守。
- **behavior_rubric 必须与冻结 cases 一致（P5-D 防不可满足契约）**：每条条款都必须能由
  spec 文本 + 下方冻结 cases 的 args/expect 直接推出；禁止写入 cases 未覆盖的新分支、
  未在 spec 出现的判定优先级/阈值/排序口径、未在 cases 中出现的字段名或枚举字面值；
  条款数量控制在 3~4 条，优先写确定性、不可变、结果与 cases 一致等可机械核对的不变量。
- `args` 是 JSON 数组，按 spec.signature 的位置参数顺序一一对应，元素必须是可 JSON
  序列化的确定性输入；`expect` 是 `run(*args)` 的完整精确返回值，必须写出所有必选字段，
  并覆盖 spec.acceptance 要求的全部字段（规格要求的字段不得遗漏；规格未要求的字段不得擅自添加）。
- `expect` 中的值必须能由规格唯一推导：优先用整数、布尔、排序列表、简单分数或
  两位小数；禁止循环小数（如 0.6666666667）、任意权重和自由文本解释字段。
- 禁止在 `expect` 中出现规格未定义的自由文本解释（如 `demote_if` 的条件句）、阈值表达式
  （如 `recent_failures>=2 or available==false`）、魔法阈值，以及规格未给出公式的分配/
  取整/排序等算法细节；若规格未规定具体算法，则只选取能由规格唯一推导的简单输入。
- **expect 字段必须可机械验证（歧义收紧）**：每个字段都必须能从 spec 与 args 按明确规则
  唯一算出。数值/计数字段（如 `retry_limit`、`priority`、`confidence`、预算/阈值类）必须
  在 spec 中写明由哪些输入、阈值与公式算出；分类/排序字段（如 `filtered`、`demoted`、
  `selected`、`order`、`direction`、`reason`）必须写明判定顺序（先判什么、后判什么）、
  边界阈值与 `reason` 枚举取值。禁止调用方未给定的隐式假设、默认值或自由推断字段；
  若某字段的语义无法从 spec 唯一确定，改用更少但无歧义的字段（仍保持 cases ≤ 2）。
- 只用确定性数据：禁止时间、随机、文件、网络、环境依赖。
- 契约一旦输出即冻结：后续只允许改实现来满足它，不允许改契约迁就实现。
"""
    return _apply_harness_prompt_variant(base_prompt, "contract")


_CONTRACT_FORBIDDEN_KEYS = (
    "demote_if", "degrade_if", "fallback_if", "condition_expr",
    "trigger_expr", "explain_text", "reason_text",
)
_CONTRACT_EXPR_RE = re.compile(r"(?:>=|<=|==|!=|\b(?:or|and)\b)")


def _contract_case_violation(case: Any, path: str) -> str:
    """检查单个 expect 是否含自由文本/阈值表达式等不可判定内容。"""
    if isinstance(case, dict):
        for k, v in case.items():
            kp = f"{path}.{k}"
            kl = str(k).lower()
            for bad in _CONTRACT_FORBIDDEN_KEYS:
                if bad in kl:
                    return f"{kp} 为自由文本/阈值说明字段"
            why = _contract_case_violation(v, kp)
            if why:
                return why
        return ""
    if isinstance(case, list):
        for i, v in enumerate(case):
            why = _contract_case_violation(v, f"{path}[{i}]")
            if why:
                return why
        return ""
    if isinstance(case, str):
        if _CONTRACT_EXPR_RE.search(case):
            return f"{path} 含阈值/布尔表达式自由文本"
        compact = case.strip()
        if len(compact) > 24 and (" " in compact or "，" in compact or "。" in compact):
            return f"{path} 含过长自由文本解释"
    return ""


_AMBIGUOUS_CONTRACT_FIELDS = (
    "retry_limit", "retry_budget", "priority", "confidence", "threshold",
    "filtered", "demoted", "selected", "order", "direction", "reason",
    "budget", "remaining_budget",
)


def _expect_field_names(value: Any, out: Optional[set] = None) -> set:
    """递归收集 expect 中的字段名（小写）。"""
    if out is None:
        out = set()
    if isinstance(value, dict):
        for k, v in value.items():
            out.add(str(k).lower())
            _expect_field_names(v, out)
    elif isinstance(value, list):
        for item in value[:2]:
            _expect_field_names(item, out)
    return out


def _contract_ambiguity_notes(cases: List[Dict[str, Any]], spec: Optional[Dict[str, Any]]) -> List[str]:
    """P3-K：轻量非阻断歧义提示——高风险字段出现在 expect 但 spec 文本未提及其定义。

    只做生成端备注/日志（不拒绝契约，避免误杀正常契约）；用于定位 r7908 类
    filtered/demoted/retry_limit 语义歧义。空列表表示无疑似歧义。
    """
    spec_text = json.dumps(spec or {}, ensure_ascii=False).lower()
    notes: List[str] = []
    seen: set = set()
    for c in cases or []:
        if not isinstance(c, dict):
            continue
        for field in sorted(_expect_field_names(c.get("expect"))):
            if field in seen or field not in _AMBIGUOUS_CONTRACT_FIELDS:
                continue
            # 字段名或核心词根（如 retry_limit -> retry / limit）在 spec 中出现则视为已声明
            roots = [part for part in str(field).split("_") if len(part) >= 4]
            if field in spec_text or (roots and all(root in spec_text for root in roots)):
                continue
            seen.add(field)
            notes.append(
                "expect 高风险字段 '%s' 未在 spec 文本中定义取值/判定口径"
                "（请机械写明公式、判定顺序与 reason 枚举，或改用更少无歧义字段）" % field
            )
    return notes


_PRIORITY_AMBIGUOUS_VALUE_PAIRS = (
    ("in_history", "duplicate_in_batch"),
)

_PRIORITY_CLARIFICATION_CLAUSE = (
    "歧义优先级澄清：同一等价载荷同时满足多个 reason 枚举时，必须先按冻结契约"
    "已定义的优先顺序归因；契约未定义时不得依赖遍历/历史命中顺序。"
)


def _iter_reason_paths(value: Any, path: str = "$") -> List[tuple]:
    """收集 expect 中键名为 reason 的字符串取值及其路径。"""
    out: List[tuple] = []
    if isinstance(value, dict):
        for k, v in value.items():
            kp = f"{path}.{k}"
            if str(k).lower() == "reason" and isinstance(v, str):
                out.append((kp, v))
            else:
                out.extend(_iter_reason_paths(v, kp))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            out.extend(_iter_reason_paths(item, f"{path}[{i}]"))
    return out


def _contract_priority_ambiguity_notes(
    cases: List[Dict[str, Any]], spec: Optional[Dict[str, Any]] = None
) -> List[str]:
    """P6-F：检测同一用例 expect 内互斥 reason 枚举共存且 spec 未定义优先级的歧义。"""
    spec_text = json.dumps(spec or {}, ensure_ascii=False).lower()
    has_priority = any(
        word in spec_text for word in ("优先", "precedence", "priority", "先于", "before")
    )
    notes: List[str] = []
    for idx, c in enumerate(cases or []):
        if not isinstance(c, dict):
            continue
        reason_items = _iter_reason_paths(c.get("expect"), f"用例#{idx}.expect")
        values = {v for _, v in reason_items}
        for pair in _PRIORITY_AMBIGUOUS_VALUE_PAIRS:
            present = [v for v in pair if v in values]
            if len(present) != len(pair):
                continue
            if has_priority and all(v.lower() in spec_text for v in pair):
                continue
            paths = [p for p, v in reason_items if v in pair]
            notes.append(
                "用例#%d 同一输入/等价项上 reason 枚举同时出现 %s，spec 未定义优先级"
                "（路径: %s）；请明确判定顺序或改用无歧义字段"
                % (idx, "/".join(pair), ", ".join(paths[:4]))
            )
    return notes


def _args_have_historical_none(args: Any) -> bool:
    """P6-Q：用例 args 中是否存在真实 None/null 的 historical_result 位置参数。"""
    if isinstance(args, dict):
        for k, v in args.items():
            if str(k).lower() == "historical_result" and v is None:
                return True
            if _args_have_historical_none(v):
                return True
        return False
    if isinstance(args, list):
        for item in args:
            if item is None:
                return True
            if _args_have_historical_none(item):
                return True
    return False


def _iter_key_field_values(value: Any, path: str = "$") -> List[tuple]:
    """P6-Q：收集 expect 中键名为 key 的字符串取值及其路径。"""
    out: List[tuple] = []
    if isinstance(value, dict):
        for k, v in value.items():
            kp = f"{path}.{k}"
            if str(k).lower() == "key" and isinstance(v, str):
                out.append((kp, v))
            else:
                out.extend(_iter_key_field_values(v, kp))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            out.extend(_iter_key_field_values(item, f"{path}[{i}]"))
    return out


def _contract_expect_contradictions(
    cases: List[Dict[str, Any]],
    spec: Optional[Dict[str, Any]] = None,
    rubric: Optional[List[str]] = None,
) -> List[str]:
    """P6-Q：机械可判的 expect 与 args/rubric 自相矛盾守卫。"""
    context = (json.dumps(spec or {}, ensure_ascii=False) + " "
               + json.dumps(rubric or [], ensure_ascii=False))
    mentions_historical = "historical_result" in context
    rubric_text = json.dumps(rubric or [], ensure_ascii=False)
    requires_index_key = "<index>#<fields>" in rubric_text or "<index>#" in rubric_text
    problems: List[str] = []
    for idx, c in enumerate(cases or []):
        if not isinstance(c, dict):
            continue
        expect = c.get("expect")
        args = c.get("args")
        if isinstance(expect, dict) and expect.get("historical_consistent") is True:
            if mentions_historical and _args_have_historical_none(args):
                problems.append(
                    "用例#%d args 中 historical_result 为 None 但 "
                    "expect.historical_consistent=true" % idx)
        if requires_index_key:
            for kp, kv in _iter_key_field_values(expect, f"用例#{idx}.expect"):
                if "#" not in kv:
                    continue
                prefix = kv.split("#", 1)[0]
                if not prefix.isdigit():
                    problems.append(
                        "用例#%d rubric 要求 key 格式 <index>#<fields>，但 %s=%r "
                        "使用非 index 前缀" % (idx, kp, kv))
    return problems


def _validate_contract_cases(
    cases: List[Dict[str, Any]],
    spec: Optional[Dict[str, Any]] = None,
    notes_out: Optional[List[str]] = None,
    rubric: Optional[List[str]] = None,
) -> str:
    """生成后轻量校验；返回不合格原因，空串表示通过。

    P6-Q：互斥 reason 枚举优先级歧义升级为阻断（contract_invalid），
    并检测 expect 与 args/rubric 的机械矛盾；均触发重生成。
    """
    for idx, c in enumerate(cases or []):
        why = _contract_case_violation(c.get("expect"), f"用例#{idx}.expect")
        if why:
            return f"contract_invalid: {why}"
    contradictions = _contract_expect_contradictions(cases, spec, rubric)
    if contradictions:
        return "contract_invalid: " + contradictions[0]
    priority_notes = _contract_priority_ambiguity_notes(cases, spec)
    if notes_out is not None:
        notes_out.extend(priority_notes)
    if priority_notes:
        return "contract_invalid: " + priority_notes[0]
    return ""


def _expect_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        return "list"
    return type(value).__name__


def _expect_shape(value: Any, depth: int = 0) -> str:
    """P4-F：把 expect 实例压缩为确定性结构 schema（键名/嵌套/列表元素类型）。"""
    if depth > 4:
        return "..."
    if isinstance(value, dict):
        items = list(value.items())
        parts = [f"{k}: {_expect_shape(v, depth + 1)}" for k, v in items[:16]]
        if len(items) > 16:
            parts.append(f"...(+{len(items) - 16} keys)")
        return "{" + ", ".join(parts) + "}" if parts else "{}"
    if isinstance(value, list):
        if not value:
            return "list[empty]"
        shapes: List[str] = []
        for item in value[:3]:
            shape = _expect_shape(item, depth + 1)
            if shape not in shapes:
                shapes.append(shape)
        for item in value[3:]:
            shape = _expect_shape(item, depth + 1)
            if shape not in shapes:
                shapes.append(shape)
                if len(shapes) >= 4:
                    break
        return "list[" + " | ".join(shapes) + "]"
    return _expect_type_name(value)


def _gen_contract_expect_schema(cases: Optional[List[Dict[str, Any]]]) -> str:
    """P4-F：为冻结契约生成显眼的 expect 字段 schema 块，供实现/重写 prompt 使用。"""
    lines = [
        "## 冻结契约 expect 字段 Schema（最高优先级；键名/层级/类型/列表顺序/枚举字面值逐项精确匹配）",
    ]
    for idx, c in enumerate(cases or []):
        exp = c.get("expect") if isinstance(c, dict) else None
        if isinstance(exp, dict):
            keys = ", ".join(str(k) for k in exp.keys())
            lines.append(f"- 用例#{idx} expect 顶层键（必须精确且仅返回这些键）: {keys}")
            lines.append(f"  结构: {_expect_shape(exp)}")
        else:
            lines.append(
                f"- 用例#{idx} expect 顶层类型: {_expect_type_name(exp)}；结构: "
                f"{_expect_shape(exp)}")
    lines.append(
        "- 必须返回 expect 列出的每一个键与嵌套字段，不得少键、多键、改名、改类型、"
        "改列表长度/顺序或改枚举字面值；自校验是严格 ==。")
    return "\n".join(lines) + "\n"


_LEDGER_CONTRACT_MAX_CHARS = 8000


def _contract_cases_for_ledger(cases: Optional[List[Dict[str, Any]]]) -> Any:
    """账本落盘用：小契约原样存，超长时保留能放下的前缀并标记截断。"""
    if not cases:
        return None
    try:
        payload = json.dumps(cases, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return None
    if len(payload) <= _LEDGER_CONTRACT_MAX_CHARS:
        return cases
    kept: List[Dict[str, Any]] = []
    used = 2
    for c in cases:
        try:
            size = len(json.dumps(c, ensure_ascii=False, default=str))
        except (TypeError, ValueError):
            break
        if used + size > _LEDGER_CONTRACT_MAX_CHARS and kept:
            break
        kept.append(c)
        used += size
    return {"truncated": True, "total_chars": len(payload),
            "total_cases": len(cases), "cases": kept}


def _normalize_contract_cases(cases: Any, min_cases: int) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(cases, list) or len(cases) < min_cases:
        return None
    out: List[Dict[str, Any]] = []
    for c in cases:
        if not isinstance(c, dict):
            return None
        args = c.get("args")
        if not isinstance(args, list) or "expect" not in c:
            return None
        out.append({"args": args, "expect": c["expect"]})
    return out if len(out) >= min_cases else None


def _contract_array_start(text: str) -> int:
    m = re.search(r'"cases"\s*:\s*\[', text)
    if m:
        return m.end() - 1
    m2 = re.search(r"\bcases\b\s*:\s*\[", text)
    if m2:
        return m2.end() - 1
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("["):
        return len(text) - len(stripped)
    return -1


def _scan_complete_array_objects(text: str, start: int) -> List[Any]:
    """从数组起点扫描完整对象元素；遇到被截断的元素即停止，保留之前完整的。"""
    out: List[Any] = []
    i = start + 1
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n,":
            i += 1
            continue
        if ch == "]":
            break
        if ch != "{":
            break
        depth = 0
        in_str = False
        esc = False
        end = -1
        j = i
        while j < n:
            c = text[j]
            if in_str:
                if esc:
                    esc = False
                elif c == "\\":
                    esc = True
                elif c == '"':
                    in_str = False
            else:
                if c == '"':
                    in_str = True
                elif c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        end = j
                        break
            j += 1
        if end < 0:
            break
        chunk = text[i:end + 1]
        obj = _loads_json_loose(chunk)
        if obj is None:
            break
        out.append(obj)
        i = end + 1
    return out


_RUBRIC_MAX_ITEMS = 8
_RUBRIC_MAX_CHARS = 200


def _normalize_behavior_rubric(value: Any) -> List[str]:
    """行为条款规范化：仅保留非空字符串，去重并限量；缺失/非法类型回退为空（旧契约兼容）。"""
    if not isinstance(value, list):
        return []
    out: List[str] = []
    seen = set()
    for item in value:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        text = text[:_RUBRIC_MAX_CHARS]
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= _RUBRIC_MAX_ITEMS:
            break
    return out


_RUBRIC_IDENT_RE = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")
_RUBRIC_EDGE_WORDS = ("优先级", "阈值", "先后顺序", "判定顺序", "排序阈值")


def _rubric_clause_alignment_notes(clause: str, cases: List[Dict[str, Any]],
                                   spec: Optional[Dict[str, Any]]) -> List[str]:
    """P5-D: lightweight consistency check between one rubric clause and frozen cases/spec.

    Flags clauses that would force implementation behavior not mechanically grounded
    in the frozen contract (unseen fields, unseen enum literals, spec-undefined
    priority/threshold/order), a root cause of overseer spec_unmet rejections.
    """
    notes: List[str] = []
    cases_text = json.dumps(cases or [], ensure_ascii=False)
    cases_low = cases_text.lower()
    spec_text = json.dumps(spec or {}, ensure_ascii=False)
    spec_low = spec_text.lower()
    known_tokens = set(_RUBRIC_IDENT_RE.findall(cases_text.lower() + " " + spec_low))
    for ident in sorted(set(_RUBRIC_IDENT_RE.findall(clause))):
        low = ident.lower()
        if low in cases_low or low in spec_low:
            continue
        # rubric clauses may be truncated at max chars -> allow unambiguous prefix
        if any(tok.startswith(low) for tok in known_tokens):
            continue
        notes.append(f"rubric 引用未在冻结 cases/spec 出现的字段标识符 '{ident}'")
    for lit in re.findall(r"[`'\"]([A-Za-z_][A-Za-z0-9_]{2,})[`'\"]", clause):
        low = lit.lower()
        if low in ("true", "false", "none", "null"):
            continue
        if lit.lower() in cases_low:
            continue
        notes.append(f"rubric 引用冻结 cases 未覆盖的字面值 '{lit}'")
    for word in _RUBRIC_EDGE_WORDS:
        if word in clause and word not in spec_text:
            notes.append(f"rubric 声明了 spec 未定义的判定口径 '{word}'")
    return notes


def _rubric_alignment_notes(cases: List[Dict[str, Any]], rubric: List[str],
                            spec: Optional[Dict[str, Any]]) -> List[str]:
    out: List[str] = []
    for idx, clause in enumerate(rubric or []):
        for note in _rubric_clause_alignment_notes(str(clause), cases, spec):
            out.append(f"条款#{idx}: {note}")
    return out


def _sanitize_behavior_rubric(cases: List[Dict[str, Any]], rubric: List[str],
                              spec: Optional[Dict[str, Any]]) -> tuple[List[str], List[str]]:
    """P5-D: drop rubrics conflicting with frozen cases/spec before contract freeze.

    Cases themselves are never modified; only over-claiming rubric clauses are
    removed and recorded as notes so the frozen contract stays satisfiable.
    """
    clean: List[str] = []
    notes: List[str] = []
    for idx, clause in enumerate(rubric or []):
        clause_notes = _rubric_clause_alignment_notes(str(clause), cases, spec)
        blocking = [n for n in clause_notes
                    if ("未定义的判定口径" in n or "未覆盖的字面值" in n)]
        if blocking:
            notes.extend(f"条款#{idx}: {n}" for n in blocking)
            continue
        if clause_notes:
            # field-identifier notes are advisory (may refer to input fields); keep clause
            notes.extend(f"条款#{idx}(提示): {n}" for n in clause_notes)
        clean.append(clause)
    return clean, notes


def _strip_trailing_commas_json(text: str) -> str:
    """移除字符串外的尾随逗号（仅用于完整闭合 JSON 的轻量容错，不补全截断）。"""
    out: List[str] = []
    in_str = False
    esc = False
    i = 0
    n = len(text or "")
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "]}":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _replace_python_literals_json(text: str) -> str:
    """字符串外把 Python 字面量 True/False/None 转为 JSON 的 true/false/null。"""
    out = []
    in_str = False
    esc = False
    i = 0
    n = len(text or "")
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        matched = False
        for word, repl in (("True", "true"), ("False", "false"), ("None", "null")):
            if text.startswith(word, i):
                prev = text[i - 1] if i > 0 else ""
                nxt = text[i + len(word)] if i + len(word) < n else ""
                if (not prev or not (prev.isalnum() or prev == "_")) and (
                        not nxt or not (nxt.isalnum() or nxt == "_")):
                    out.append(repl)
                    i += len(word)
                    matched = True
                    break
        if matched:
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _loads_json_loose(snippet: str) -> Any:
    """严格 json.loads 优先；失败时对完整闭合文本做尾随逗号/Python 字面量修复重试。"""
    s = (snippet or "").strip().lstrip("\ufeff").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except (json.JSONDecodeError, ValueError, TypeError):
        pass
    candidates = [_strip_trailing_commas_json(s)]
    candidates.append(_replace_python_literals_json(candidates[0]))
    for fixed in candidates:
        if fixed == s:
            continue
        try:
            return json.loads(fixed)
        except (json.JSONDecodeError, ValueError, TypeError):
            continue
    return None


def _json_matching_end(text: str, start: int) -> int:
    """从 start 处的 { 或 [ 扫描到配对的闭合位置；不闭合返回 -1。"""
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return i
            if depth < 0:
                return -1
    return -1


def _scan_json_payloads(text: str) -> List[Any]:
    """按出现顺序扫描文本中的完整 JSON 值（容忍前后说明文字与尾随逗号）。"""
    out: List[Any] = []
    i = 0
    n = len(text or "")
    while i < n:
        ch = text[i]
        if ch in "{[":
            end = _json_matching_end(text, i)
            if end > i:
                value = _loads_json_loose(text[i:end + 1])
                if value is not None:
                    out.append(value)
                    i = end + 1
                    continue
        i += 1
    return out


def _contract_payload_cases_and_rubric(
    obj: Any,
) -> tuple[Optional[List[Dict[str, Any]]], List[str]]:
    cases: Any = None
    rubric: List[str] = []
    if isinstance(obj, dict):
        cases = obj.get("cases")
        rubric = _normalize_behavior_rubric(obj.get("behavior_rubric"))
    elif isinstance(obj, list):
        cases = obj
    if isinstance(cases, list) and cases:
        out = _normalize_contract_cases(cases, 1)
        if out is not None:
            return out, rubric
    return None, []


def _contract_json_candidates(text: str) -> List[Any]:
    """契约 JSON 候选：整段/围栏块/文本内平衡扫描，不依赖最后一段 JSON 的位置。"""
    raw = (text or "").lstrip("\ufeff")
    out: List[Any] = []
    direct = _loads_json_loose(raw)
    if direct is not None:
        out.append(direct)
    for _lang, block in reversed(_fenced_blocks(raw)):
        value = _loads_json_loose(block)
        if value is not None:
            out.append(value)
    out.extend(_scan_json_payloads(raw))
    return out


def _parse_contract_bundle(text: str) -> tuple[Optional[List[Dict[str, Any]]], List[str]]:
    """解析契约：返回 (cases, behavior_rubric)。旧响应无 rubric 时 rubric=[]（兼容旧路径）。"""
    raw = text or ""
    parsed: Optional[List[Dict[str, Any]]] = None
    parsed_rubric: List[str] = []
    for obj in _contract_json_candidates(raw):
        out, rubric = _contract_payload_cases_and_rubric(obj)
        if out is not None:
            parsed, parsed_rubric = out, rubric
    if parsed is not None:
        return parsed, parsed_rubric
    # 截断/裸 JSON 恢复：从 cases 数组里挑出已完整闭合的用例，至少 2 个才采信。
    start = _contract_array_start(raw)
    if start >= 0:
        objs = _scan_complete_array_objects(raw, start)
        if len(objs) >= 2:
            recovered = _normalize_contract_cases(objs, 2)
            if recovered is not None and len(recovered) >= 2:
                logger.info("契约截断恢复成功: recovered_cases=%d", len(recovered))
                return recovered, []
    # 外层对象未闭合时，从平衡扫描得到的已闭合对象里挑出契约用例（至少 2 个）。
    body = raw.lstrip("\ufeff")
    lead = body.lstrip()
    outer_unclosed = (
        lead[:1] in ("{", "[")
        and _json_matching_end(body, len(body) - len(lead)) < 0)
    if outer_unclosed:
        loose = [
            obj for obj in _scan_json_payloads(body)
            if isinstance(obj, dict) and isinstance(obj.get("args"), list)
            and "expect" in obj
        ]
        if len(loose) >= 2:
            recovered = _normalize_contract_cases(loose, 2)
            if recovered is not None and len(recovered) >= 2:
                logger.info("契约截断恢复成功: recovered_cases=%d", len(recovered))
                return recovered, []
    return None, []


def _parse_contract(text: str) -> Optional[List[Dict[str, Any]]]:
    cases, _rubric = _parse_contract_bundle(text)
    return cases


def _contract_reply_truncated(reply: str) -> bool:
    """契约回复截断判定：同时覆盖围栏与无围栏裸 JSON 的括号/字符串闭合。"""
    text = (reply or "").lstrip("\ufeff")
    if _reply_has_unclosed_fence(text):
        return True
    stripped = text.lstrip()
    if stripped[:1] in ("{", "["):
        start = len(text) - len(stripped)
        if _json_matching_end(text, start) < 0:
            payloads = _scan_json_payloads(text)
            contract_like = sum(
                1 for obj in payloads
                if _contract_payload_cases_and_rubric(obj)[0] is not None)
            if len(payloads) >= 2 or (len(payloads) >= 1 and contract_like == 0):
                return True
    fenced = list(re.finditer(r"```(?:json)?\s*\n?(.*?)(?:```|$)", text, re.DOTALL))
    region = fenced[-1].group(1) if fenced else ""
    if not region:
        starts = [p for p in (text.find("{"), text.find("[")) if p >= 0]
        if not starts:
            return False
        s = min(starts)
        last = max(text.rfind("}"), text.rfind("]"))
        region = text[s:last + 1] if last >= s else text[s:]
    if not region.strip():
        return False
    return _delimiter_balance(region) != ""


def _build_contract_probe(name: str, cases: List[Dict[str, Any]],
                          rubric: Optional[List[str]] = None) -> str:
    payload = json.dumps(cases, ensure_ascii=False)
    rubric_items = _normalize_behavior_rubric(rubric)
    rubric_block = ""
    if rubric_items:
        rubric_block = (
            "BEHAVIOR_RUBRIC = json.loads("
            + repr(json.dumps(rubric_items, ensure_ascii=False)) + ")\n\n"
            "def test_behavior_rubric_declared():\n"
            "    # 验收测试以 behavior_rubric 为输入：条款必须随测试固化（实现无关）。\n"
            "    assert BEHAVIOR_RUBRIC and all(isinstance(x, str) and x.strip()\n"
            "                                   for x in BEHAVIOR_RUBRIC)\n\n"
        )
    return (
        "# -*- coding: utf-8 -*-\n"
        "import json\n"
        "from auto_evolve.engine import feature_registry\n\n"
        f"CASES = json.loads({payload!r})\n\n"
        + rubric_block
        + "def test_contract_cases():\n"
        "    for c in CASES:\n"
        f"        got = feature_registry.call({name!r}, *c['args'])\n"
        "        assert got == c['expect'], (\n"
        "            'args=%r expect=%r got=%r' % (c['args'], c['expect'], got))\n"
    )


def _gen_impl_prompt(spec: Dict[str, Any], feedback: str = "",
                     cases: Optional[List[Dict[str, Any]]] = None,
                     rubric: Optional[List[str]] = None) -> str:
    from . import feature_registry as _fr

    catalog = _fr.describe_features()
    repair = (
        f"\n## 上一轮执行反馈（按 expected vs actual 键级差异逐项修改实现；契约本身不可改）\n"
        f"{feedback[:2200]}\n"
        if feedback else ""
    )
    rubric_items = _normalize_behavior_rubric(rubric)
    rubric_block = ""
    if rubric_items:
        rubric_block = (
            "\n## 行为条款 behavior_rubric（实现无关；必须逐条满足）\n"
            + "\n".join(f"- {item}" for item in rubric_items)
            + "\n"
        )
    contract = ""
    if cases:
        contract = (
            "\n## 冻结验收契约（必须逐条精确满足；不得修改契约）\n"
            + _gen_contract_expect_schema(cases)
            + "\n### 完整冻结 cases JSON（args 与 expect 字面值以此为准）\n"
            + json.dumps(cases, ensure_ascii=False, indent=1)[:4000]
            + "\n实现必须对每个用例返回与 expect 完全一致的结构与值。\n"
            + "若 expect 含小数，请按 expect 的字面精度 round 后再返回（自校验为精确 ==）。\n"
        )
    base_prompt = f"""请为 YANZHITI 自进化系统**实现一个全新的独立能力模块**。

## 能力规格
{json.dumps(spec, ensure_ascii=False, indent=1)}
## 已有能力（不要重复）
{json.dumps(catalog, ensure_ascii=False)}
{contract}{rubric_block}
## 硬性要求
- 输出**纯 Python 代码**（可用 ```python 围栏），不要任何解释文字。
- 导出 `NAME = "{spec['name']}"`、`CAPABILITY = "{spec['capability']}"`、`run(...)`。
- 额外导出 `CONSUMER = "<哪个现有模块会调用它>"`（接线门要求）。
- 纯函数/纯计算：禁止任何 I/O、网络、子进程、动态执行、全局状态修改。
- 只依赖 Python 标准库（typing/collections/math/re/json/dataclasses 等）；如确需本地模块，
  仅可使用 `from auto_evolve.engine import feature_registry`，不得凭空 import 不存在的符号。
- 必须满足冻结的验收契约；契约不可修改，只能改实现。
- 输出必须**完整到文件末尾**：闭合所有括号/字符串与 ``` 围栏，完整实现 NAME/CAPABILITY/
  CONSUMER/run 并在 run 中写出 return；不要输出省略号或半截函数。{repair}
"""
    return _apply_harness_prompt_variant(base_prompt, "impl")


def _gen_combined_prompt(spec: Dict[str, Any], feedback: str = "",
                         rubric: Optional[List[str]] = None) -> str:
    """兼容路径：单次同时生成能力模块与验收测试（仅在契约解析失败时使用）。"""
    from . import feature_registry as _fr

    catalog = _fr.describe_features()
    repair = (
        f"\n## 上一轮执行反馈（必须据此修复，保持规格不变）\n{feedback[:1800]}\n"
        f"禁止删断言或改成 assert True；只有实现确有逻辑 bug 时才改实现。\n"
        if feedback else ""
    )
    rubric_items = _normalize_behavior_rubric(rubric)
    rubric_block = ""
    if rubric_items:
        rubric_block = (
            "\n## 行为条款 behavior_rubric（实现无关；测试与实现都必须满足）\n"
            + "\n".join(f"- {item}" for item in rubric_items)
            + "\n"
        )
    base_prompt = f"""请为 YANZHITI 自进化系统**同时实现一项全新独立能力 + 它的 pytest 验收测试**。

## 能力规格
{json.dumps(spec, ensure_ascii=False, indent=1)}
## 已有能力（不要重复）
{json.dumps(catalog, ensure_ascii=False)}
{rubric_block}
## 输出格式（严格两段，不要任何其它解释文字）
### feature
```python
# 完整模块代码：导出 NAME = "{spec['name']}"、CAPABILITY、CONSUMER、run(...)
```
### test
```python
# 完整 pytest 测试代码：通过 from auto_evolve.engine import feature_registry
# 并调用 feature_registry.call("{spec['name']}", ...) 验证真实能力
```

## 硬性要求
- 能力模块纯函数/纯计算：禁止 I/O、网络、子进程、动态执行、全局状态修改；
  只依赖标准库（测试仅可使用 `from auto_evolve.engine import feature_registry`），
  不得凭空 import 不存在的本地符号；≤ 120 行，圈复杂度 ≤ 8，边界输入不抛异常。
- 测试至少 2 个确定性用例（典型 + 边界）；测试必须严格按实现的真实返回结构
  断言（不得凭空假设返回键名，例如实现返回 channel_updates 就不要访问 channels）。
- 输出必须完整到文件末尾：闭合所有括号/字符串与 ``` 围栏，实现与测试都要完整。{repair}
"""
    return _apply_harness_prompt_variant(base_prompt, "combined")


def _extract_pair(text: str) -> tuple[str, str]:
    """从「契约 JSON + 多个代码围栏 + 解释文字」的混合回复里稳定挑出实现与测试。

    优先按 ``### feature`` / ``### test`` 标题分节（支持外层套围栏）；否则按块内容
    特征（NAME+run 认实现、def test_/feature_registry 认测试）分类，绝不按围栏顺序猜。
    """
    sections = _labeled_sections(text)
    if "feature" in sections or "test" in sections:
        feat = _best_in_section(sections.get("feature", ""), "feature")
        test = _best_in_section(sections.get("test", ""), "test")
        if feat and test:
            return feat, test

    blocks = [c.strip() for _, c in _fenced_blocks(text) if not _is_jsonish(c)]
    feature_idx = -1
    best_feat, best_feat_score = "", 0
    for idx, code in enumerate(blocks):
        if _looks_like_feature(code):
            score = _score_block(code, "feature")
            if score > best_feat_score:
                feature_idx, best_feat, best_feat_score = idx, code, score
    test_idx = -1
    best_test, best_test_score = "", 0
    for idx, code in enumerate(blocks):
        if idx == feature_idx:
            continue
        if _looks_like_test(code):
            score = _score_block(code, "test")
            if score > best_test_score:
                test_idx, best_test, best_test_score = idx, code, score
    if feature_idx >= 0 and test_idx >= 0:
        return best_feat, best_test
    if feature_idx >= 0:
        return best_feat, ""
    return "", ""


_CONTRACT_BASE_TOKENS = 6000
_CONTRACT_TOKEN_STEP = 2000
_CONTRACT_TOKEN_CAP = 12000


def _contract_token_budgets(spec: Dict[str, Any]) -> tuple[int, ...]:
    """契约生成预算序列：按 spec 长度自适应起点，逐次重试递增，上限 12000。"""
    base = _CONTRACT_BASE_TOKENS
    try:
        spec_len = len(json.dumps(spec, ensure_ascii=False))
    except (TypeError, ValueError):
        spec_len = 0
    if spec_len > 2500:
        base = _CONTRACT_BASE_TOKENS + _CONTRACT_TOKEN_STEP
    return tuple(
        min(_CONTRACT_TOKEN_CAP, base + _CONTRACT_TOKEN_STEP * i)
        for i in range(3)
    )


def _propose_contract_bundle(
    llm, spec: Dict[str, Any]
) -> tuple[Optional[List[Dict[str, Any]]], List[str], str]:
    """生成并解析契约；返回 (cases, behavior_rubric, fallback_reason)。

    旧契约响应无 behavior_rubric 时 rubric=[]，调用方回退旧路径（不额外要求 rubric），
    保证旧契约兼容；cases 一旦生成即冻结不可改。
    """
    if not _contract_enabled():
        return None, [], "contract_disabled"
    reason = ""
    for tokens in _contract_token_budgets(spec):
        prompt = _gen_contract_prompt(spec)
        if reason:
            if reason.startswith("contract_invalid"):
                prompt += (
                    "\n\n## 上一次契约不合格，请重新生成\n"
                    + reason[:400]
                    + "\n必须移除自由文本解释/阈值表达式/魔法阈值和规格未定义字段，"
                      "同时覆盖 spec.acceptance 要求的全部字段；只输出完整闭合 JSON。\n")
            else:
                prompt += (
                    "\n\n## 上一次输出被截断或无法解析，请更精简但仍完整\n"
                    "只输出一个完整闭合的 JSON 对象；cases 最多 2 个，控制总长度 ≤ 1000 字符。\n")
        try:
            reply = llm.chat(
                [{"role": "user", "content": prompt}],
                temperature=0.1, max_tokens=tokens,
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("[FeatureFoundry] 契约生成异常，退回单次生成路径: %s", exc)
            return None, [], f"contract_exception: {str(exc)[:200]}"
        cases, rubric = _parse_contract_bundle(reply)
        if cases is not None:
            priority_notes: List[str] = []
            invalid = _validate_contract_cases(
                cases, spec=spec, notes_out=priority_notes, rubric=rubric)
            if not invalid:
                ambiguity = _contract_ambiguity_notes(cases, spec)
                if priority_notes:
                    ambiguity = list(priority_notes) + list(ambiguity)
                if ambiguity:
                    logger.info(
                        "[FeatureFoundry] 契约字段歧义提示（非阻断，max_tokens=%d）: %s",
                        tokens, "；".join(ambiguity[:5]),
                    )
                rubric, rubric_notes = _sanitize_behavior_rubric(cases, rubric, spec)
                if rubric_notes:
                    logger.info(
                        "[FeatureFoundry] 契约 rubric 一致性裁剪（max_tokens=%d）: %s",
                        tokens, "；".join(rubric_notes[:5]),
                    )
                if priority_notes:
                    if _PRIORITY_CLARIFICATION_CLAUSE not in rubric:
                        if len(rubric) >= _RUBRIC_MAX_ITEMS:
                            rubric = rubric[: _RUBRIC_MAX_ITEMS - 1]
                        rubric = list(rubric) + [_PRIORITY_CLARIFICATION_CLAUSE]
                return cases, rubric, ""
            reason = invalid
            logger.info("[FeatureFoundry] 契约不合格(max_tokens=%d): %s",
                        tokens, reason[:200])
            continue
        truncated = _contract_reply_truncated(reply)
        reason = (f"contract_parse_failed(truncated={truncated}): "
                  + _extraction_diagnostic(reply))
        logger.info("[FeatureFoundry] 契约解析失败(max_tokens=%d, truncated=%s): %s",
                    tokens, truncated, reason)
    logger.info("[FeatureFoundry] 契约解析失败，退回单次生成路径: %s", reason)
    return None, [], reason


def _propose_contract_detailed(llm, spec: Dict[str, Any]) -> tuple[Optional[List[Dict[str, Any]]], str]:
    """兼容包装：只返回 (cases, fallback_reason)；rubric 由 bundle 版本提供。"""
    cases, _rubric, reason = _propose_contract_bundle(llm, spec)
    return cases, reason


# ---------------------------------------------------------------------------
# 差分门
# ---------------------------------------------------------------------------
def _repeat_runs() -> int:
    """配对重复评估次数：默认 2（至少 2，最多 5），可用 YZT_FOUNDRY_REPEAT_RUNS 覆盖。"""
    try:
        value = int(os.environ.get("YZT_FOUNDRY_REPEAT_RUNS", "2"))
    except (TypeError, ValueError):
        value = 2
    return max(2, min(5, value))


def _differential_gate(test_target: Path, feat_path: Path) -> Dict[str, Any]:
    """① 移出新模块 → 测试必须失败；② 放回 → 测试必须通过。

    并发安全：进程内 ``_DIFF_LOCK`` 串行化；隔离目录为
    ``_diff_quarantine/<pid>_<rand>``，用 ``os.replace`` 原子改名，避免与 daemon
    的 sweep_orphans/另一 foundry 线程抢同一文件。若第一次「旧树也通过」则自动
    重跑一次（并发清理可能造成瞬时假通过），两次都 False 才判 failed。
    """
    with _DIFF_LOCK:
        quar = feat_path.parent / "_diff_quarantine" / f"{os.getpid()}_{uuid.uuid4().hex[:8]}"
        quar.mkdir(parents=True, exist_ok=True)
        tmp = quar / feat_path.name

        def _run_old_tree() -> bool:
            try:
                if tmp.exists():
                    tmp.unlink()
                os.replace(feat_path, tmp)
                sys.modules.pop(f"auto_evolve.engine.features.{feat_path.stem}", None)
                ok_old, _ = _run_pytest(test_target)
                return not ok_old
            finally:
                if tmp.exists():
                    if feat_path.exists():
                        feat_path.unlink()
                    os.replace(tmp, feat_path)

        old_failed = _run_old_tree()
        retried = False
        if not old_failed:
            # 可能是并发 sweep 在窗口内把文件又挪走/恢复，自动重跑一次再定论
            retried = True
            old_failed = _run_old_tree()
        sys.modules.pop(f"auto_evolve.engine.features.{feat_path.stem}", None)
        # 配对重复评估：候选（新树）同一测试集重复执行至少 2 次；首次通过后翻转为失败
        # 即记 negative_flip（既有正确用例变错误），不允许放行。
        repeat = _repeat_runs()
        new_results: List[bool] = []
        for _ in range(repeat):
            sys.modules.pop(f"auto_evolve.engine.features.{feat_path.stem}", None)
            ok_new, _ = _run_pytest(test_target)
            new_results.append(bool(ok_new))
        ok_new = bool(new_results) and all(new_results)
        new_negative_flips = sum(
            1 for i, ok in enumerate(new_results)
            if ok and any(not later for later in new_results[i + 1:])
        )
        if not ok_new and not any(not r for r in new_results):
            new_negative_flips = 1
        try:
            if quar.is_dir() and not any(quar.iterdir()):
                quar.rmdir()
        except OSError:
            pass
        return {"old_tree_failed": bool(old_failed),
                "new_tree_passed": ok_new,
                "retried": retried,
                "repeated_runs": len(new_results),
                "new_tree_runs": new_results,
                "negative_flips": new_negative_flips}



# ---------------------------------------------------------------------------
# 启动一致性清理
# ---------------------------------------------------------------------------
def _is_production_referenced(name: str, root: Path = ROOT) -> bool:
    """在 features/ 之外的生产源码里查找是否真实调用该能力。

    P1-D：product 域能力的消费点在 core/、dual_model_gateway/ 等产品目录，
    不能只扫 auto_evolve/，否则真实接线的 product 能力永远判 unwired。
    """
    needles = (f'call("{name}"', f"call('{name}'",
               f'get_feature("{name}"', f"get_feature('{name}'")
    bases = [root / "auto_evolve"]
    try:
        from .feature_archive import PRODUCT_PREFIXES
    except Exception:  # noqa: BLE001
        PRODUCT_PREFIXES = ()
    for prefix in PRODUCT_PREFIXES:
        p = root / prefix.rstrip("/")
        if p.is_dir():
            bases.append(p)
    for base in bases:
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if "features" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(n in text for n in needles):
                return True
    return False


# 种子能力：foundry 账本出现之前就存在、被生产消费的能力。这里只负责**写入**
# 显式 seeded 账本行（pinned=true），sweep 是否放行完全由账本决定，不做代码豁免。
SEED_RECORDS: List[Dict[str, Any]] = [
    {
        "name": "rejection_digest",
        "files": ["auto_evolve/engine/features/feat_rejection_digest.py",
                  "tests/unit/evolved_features/test_feat_rejection_digest.py"],
        "reason": "foundry 之前的种子能力：被 feature_proposal 真实消费，"
                  "并被只读 ground-truth test_feature_foundry.py 覆盖；显式钉住防止误清扫。",
    },
]


def ensure_seed_records(ledger_path: Optional[Path] = None) -> List[str]:
    """为尚无 adopted/seeded 记录的种子能力补写 ``status=seeded, pinned=true`` 行。"""
    lpath = Path(ledger_path) if ledger_path else LEDGER
    rows = _read_ledger(ledger_path)
    present = {r.get("name") for r in rows
               if r.get("status") in ("seeded", "adopted")}
    added: List[str] = []
    for seed in SEED_RECORDS:
        if seed["name"] in present:
            continue
        _record_to(lpath, {
            "ts": time.time(), "name": seed["name"], "status": "seeded",
            "pinned": True, "files": seed["files"], "reason": seed["reason"],
        })
        added.append(seed["name"])
        logger.info("[FeatureFoundry] 种子能力已记账: %s (pinned)", seed["name"])
    return added


def _keep_capability_names(rows: List[Dict[str, Any]]) -> set[str]:
    """P3-I：账本里已登记/有保留证据的能力名（adopted/seeded/任何 wiring 记录）。"""
    keep: set[str] = set()
    for row in rows:
        name = row.get("name")
        if not name:
            continue
        status = str(row.get("status") or "")
        if (status in ("adopted", "seeded")
                or status.startswith("wiring")
                or row.get("wired") is True):
            keep.add(str(name))
    return keep


def _quarantine_capability_files(
    name: str,
    feat_path: Path,
    test_path: Path,
    feature_dir: Optional[Path] = None,
    test_dir: Optional[Path] = None,
) -> List[str]:
    """把指定能力产物移到 `_quarantine/`（绝不直接删除，幂等）；返回移入路径。"""
    fdir = Path(feature_dir) if feature_dir else FEATURE_DIR
    tdir = Path(test_dir) if test_dir else TEST_DIR
    quar = fdir / "_quarantine"
    moved: List[str] = []
    paths = [Path(feat_path), Path(test_path)]
    # 兼容调用方传入的路径不在目标目录下的情况（测试临时目录）
    for p in paths:
        try:
            if not p.exists():
                continue
            quar.mkdir(parents=True, exist_ok=True)
            dst = quar / p.name
            if dst.exists():
                dst.unlink()
            p.rename(dst)
            moved.append(str(dst))
        except OSError as exc:  # noqa: BLE001
            logger.warning("[FeatureFoundry] 产物隔离失败 %s: %s", p, exc)
    if moved:
        sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
    return moved


def _discard_rejected_artifacts(
    name: str,
    feat_path: Path,
    test_path: Path,
    feature_dir: Optional[Path] = None,
    test_dir: Optional[Path] = None,
) -> None:
    """rejected 收尾：立即删除顶层产物；删除失败则移入 quarantine，绝不滞留 features/。"""
    leftovers: List[Path] = []
    for p in (Path(feat_path), Path(test_path)):
        try:
            if not p.exists():
                continue
            p.unlink()
        except OSError:
            if p.exists():
                leftovers.append(p)
    if leftovers:
        _quarantine_capability_files(
            name, leftovers[0],
            leftovers[1] if len(leftovers) > 1 else leftovers[0].with_name("__none__"),
            feature_dir, test_dir,
        )
    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)


def sweep_orphans(feature_dir: Optional[Path] = None,
                  test_dir: Optional[Path] = None,
                  ledger_path: Optional[Path] = None,
                  names: Optional[List[str]] = None) -> List[str]:
    """把账本外/仅 rejected 登记的能力文件移到 `_quarantine/`，写 status=swept。

    ``names`` 可限定只清理某些能力（便于测试/手动演示）。成对的测试文件一并移走。
    绝不直接删除；放行依据**账本记录**：有 ``adopted`` / ``seeded`` / 任何 ``wiring*``
    记录的能力一律不清扫；账本仅 rejected 或根本没有登记行的遗留文件会被隔离。
    """
    fdir = Path(feature_dir) if feature_dir else FEATURE_DIR
    tdir = Path(test_dir) if test_dir else TEST_DIR
    rows = _read_ledger(ledger_path)
    keep = _keep_capability_names(rows)
    quar = fdir / "_quarantine"
    swept: List[str] = []
    if not fdir.is_dir():
        return swept
    for path in sorted(fdir.glob("feat_*.py")):
        name = path.stem[5:]
        if names is not None and name not in names:
            continue
        if name in keep:
            continue
        if _is_production_referenced(name):
            logger.info("[FeatureFoundry] 跳过仍在生产消费的能力，不当作孤儿: %s", name)
            continue
        moved = _quarantine_capability_files(
            name, path, tdir / f"test_feat_{name}.py", fdir, tdir,
        )
        if not moved and path.exists():
            logger.warning("[FeatureFoundry] 孤儿清理失败 %s", name)
            continue
        _record_to(Path(ledger_path) if ledger_path else LEDGER,
                   {"ts": time.time(), "name": name, "status": "swept", "files": moved})
        swept.append(name)
        logger.info("[FeatureFoundry] 孤儿已隔离: %s → %s", name, quar)
    return swept


# ---------------------------------------------------------------------------
# 接线门
# ---------------------------------------------------------------------------
_TARGET_PATH_RE = re.compile(r"[A-Za-z0-9_./\\-]+\.py")


def _archive_mark(name: str, status: str) -> None:
    """更新能力档案的 wired/unwired 状态并输出可 grep 统计；失败静默降级。"""
    try:
        from .feature_archive import FeatureArchive

        archive = FeatureArchive()
        archive.mark_status(name, status)
        archive.log_stats()
        archive.observe_diversity()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] 能力档案更新降级: %s", exc)


_MECHANISM_HINTS = (
    ("evaluate", ("预检", "审计", "校验", "验证", "打分", "评分", "判定", "preflight",
                  "auditor", "witness", "resolver")),
    ("extract", ("提取", "抽取", "解析", "合成", "归因", "摘要", "digest",
                 "synthesizer")),
    ("route", ("路由", "规划", "调度", "重排", "分流", "分配", "diversity",
               "planner", "router", "escape")),
    ("filter", ("分簇", "聚类", "归类", "过滤", "分类", "去重", "triage",
                "cluster")),
)


def _infer_mechanism(spec: Dict[str, Any]) -> str:
    """从能力文本推断机制轴，保证历史 adopted 能力能落到不同网格。"""
    try:
        from .feature_archive import MECHANISMS
    except Exception:  # noqa: BLE001
        MECHANISMS = ("filter", "route", "extract", "evaluate")
    mech = str(spec.get("mechanism") or "").strip().lower()
    if mech in MECHANISMS:
        return mech
    name = str(spec.get("name") or "").lower()
    for mech_name, hints in _MECHANISM_HINTS:
        if any(str(h).lower() in name for h in hints):
            return mech_name
    text = " ".join(str(spec.get(k) or "") for k in
                    ("capability", "rationale", "consumer")).lower()
    for mech_name, hints in _MECHANISM_HINTS:
        if any(str(h).lower() in text for h in hints):
            return mech_name
    return "evaluate"


def _archive_record_spec(name: str, spec: Dict[str, Any], status: str,
                         round_num: Optional[int] = None) -> None:
    """把真实提案/adoption 连同 round 与 name 记进能力档案（失败静默）。"""
    try:
        from .feature_archive import FeatureArchive

        archive = FeatureArchive()
        enriched = dict(spec or {})
        if not enriched.get("mechanism"):
            enriched["mechanism"] = _infer_mechanism(enriched)
        archive.record(name, enriched, status=status, round_num=round_num)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] 提案/adoption 落档降级: %s", exc)


def _archive_fitness(name: str, record: Dict[str, Any]) -> None:
    """把真 fitness 的 baseline/candidate 数与 verdict 落进能力档案（失败静默）。"""
    try:
        from .feature_archive import FeatureArchive

        FeatureArchive().mark_fitness(name, record)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] fitness 落档降级: %s", exc)


def sync_archive_from_ledger(ledger_path: Optional[Path] = None) -> List[str]:
    """把账本里已有的真实 adopted/seeded 能力补录进能力档案。

    P1-B 的 feature_archive.json 曾被测试/手工 demo 用 6 条 p1b_* 条目覆盖，
    导致真实 adopted 能力一条不剩、cells/domains 骤降。这里以账本为真源做幂等
    回填：只补档案缺失的条目，不覆盖已存在的提案记录。
    """
    added: List[str] = []
    try:
        from .feature_archive import FeatureArchive

        rows = _read_ledger(ledger_path)
        archive = FeatureArchive()
        existing = set((archive._state.get("entries") or {}).keys())
        latest: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            nm = str(row.get("name") or "")
            st = str(row.get("status") or "")
            if nm and st in ("adopted", "seeded"):
                latest[nm] = row
        for nm, row in latest.items():
            if nm in existing:
                continue
            spec = row.get("spec") if isinstance(row.get("spec"), dict) else {}
            spec = dict(spec or {})
            spec.setdefault("capability", row.get("capability") or "")
            spec.setdefault("consumer", row.get("consumer") or "")
            spec.setdefault("target_module", row.get("target_module") or "")
            spec["mechanism"] = _infer_mechanism(spec)
            status = "wired" if _is_production_referenced(nm) else "unwired"
            rnd = row.get("round")
            try:
                rnd = int(rnd) if rnd is not None else None
            except (TypeError, ValueError):
                rnd = None
            archive.record(nm, spec, status=status, round_num=rnd)
            added.append(nm)
        if added:
            logger.info("[FeatureFoundry] 能力档案回填真实能力 %d 条: %s",
                        len(added), ", ".join(sorted(added)))
            archive.log_stats()
            archive.observe_diversity()
        # 修复历史迁移把能力 domain 改成岛屿名的污染（domain 应为真实归属）。
        archive.reconcile_domains()
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] 能力档案回填降级: %s", exc)
    return added


def _wiring_candidate_targets(texts: List[str]) -> List[str]:
    """从 consumer/target_module/规格文本推导真实生产模块路径。

    优先采用仓库中真实存在的路径（含 dual_model_gateway/ 等产品模块），
    不再硬编码把接线目标退化为 auto_evolve/engine/__init__.py。
    """
    found: List[str] = []
    for text in texts:
        for raw in _TARGET_PATH_RE.findall(str(text or "")):
            path = raw.replace("\\", "/")
            if path.startswith("./"):
                path = path[2:]
            if path not in found:
                found.append(path)
    viable = [p for p in found if (ROOT / p).is_file()]
    if not viable:
        try:
            from .llm_rsi import _self_modifiable_files_for_prompt
            allowed = set(_self_modifiable_files_for_prompt())
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureFoundry] 白名单读取失败: %s", exc)
            allowed = set()
        viable = [p for p in found if p in allowed]
        if not viable:
            fallback = "auto_evolve/engine/feature_registry.py"
            if (ROOT / fallback).is_file():
                viable = [fallback]
            elif allowed:
                usable = sorted(p for p in allowed if not p.endswith("__init__.py"))
                if usable:
                    viable = [usable[0]]
    return viable[:3]


def _enqueue_wiring_task(name: str, spec: Dict[str, Any]) -> Optional[str]:
    """把 unwired 能力投递到既有 RealTaskQueue；返回 task_id，已存在返回其 id。"""
    task_id = f"wiring_{name}"
    try:
        from . import real_task_queue as rtq

        qpath = rtq.RealTaskQueue.path()
        rows = rtq.RealTaskQueue.load_all()
        if any(str(r.get("task_id")) == task_id for r in rows):
            return task_id
        consumer = str(spec.get("consumer") or "")
        target_module = str(spec.get("target_module") or "")
        targets = _wiring_candidate_targets([
            target_module, consumer,
            str(spec.get("rationale") or ""), str(spec.get("capability") or ""),
        ])
        whitelist_ok, bad = rtq.RealTaskQueue.check_targets(targets)
        wiring_proposal = {
            "name": name,
            "consumer": consumer,
            "target_files": list(targets),
            "suggested_call": f'feature_registry.call("{name}", ...)',
            "acceptance_grep": f'feature_registry.call("{name}"',
            "suggested_test": f"tests/unit/evolved_features/test_feat_{name}.py",
            "whitelist_ok": bool(whitelist_ok),
            "bad_targets": list(bad),
            # P3-F：wiring 任务交给外部 wiring_worker/人工执行，通用 LLM 执行器不得消费。
            "awaiting_external_executor": True,
        }
        row = {
            "task_id": task_id,
            "kind": "wiring",
            "consumer": "wiring_worker",
            "awaiting_external_executor": True,
            "title": f"接线自进化能力: {name}",
            "target_files": targets,
            "acceptance_test": (
                f'grep feature_registry.call("{name}" 在 auto_evolve/ 下命中'
                " 且主循环单测通过"),
            "status": "pending",
            "priority": 20,
            "evidence": {
                "name": name,
                "capability": str(spec.get("capability") or ""),
                "consumer": consumer,
                "source": "feature_foundry.check_wiring",
            },
            "wiring_proposal": wiring_proposal,
            "created_at": rtq._utc_now(),
            "whitelist_ok": bool(whitelist_ok),
        }
        if bad:
            row["evidence"]["bad_targets"] = bad
        if not rtq._write_rows(qpath, rows + [row]):
            return None
        logger.info(
            "[FeatureFoundry] 接线任务已入队: %s targets=%s whitelist_ok=%s "
            "awaiting_external_executor=True bad_targets=%s → %s",
            name, targets, whitelist_ok, bad, qpath,
        )
        return task_id
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FeatureFoundry] 接线任务入队失败 %s: %s", name, exc)
        return None


def check_wiring(name: Optional[str] = None, rounds_since: int = 5,
                 ledger_path: Optional[Path] = None,
                 current_round: int = 0) -> Dict[str, Any]:
    """检测 adopted 能力是否被生产代码真实调用，并把 wired/true|false 回写账本。

    节流：同一能力两次检测间隔须 ≥ ``rounds_since`` 轮（依据上一条 ``wiring``
    记录的 round）；未到间隔返回 ``throttled``。但 adopted 后 5 轮观察窗已到期
    （age > WIRING_ROUNDS_THRESHOLD）且尚未入队的未接线能力，即使在节流期内也要
    立即复检，保证到期后的紧接下一轮完成入队。命中则追加 ``wired=true``，否则追加
    ``wired=false`` 并记日志（含本次累计 unwired 计数）。
    """
    if ledger_path is None and not os.environ.get("YZT_FEATURE_ARCHIVE", "").strip():
        # 只用真实账本/真实档案回填；测试传临时账本或覆盖档案路径时绝不触碰生产数据。
        sync_archive_from_ledger()
    rows = _read_ledger(ledger_path)
    lpath = Path(ledger_path) if ledger_path else LEDGER
    adopted: Dict[str, Dict[str, Any]] = {}
    wired: Dict[str, bool] = {}
    last_round: Dict[str, int] = {}
    unwired_counts: Dict[str, int] = {}
    adopted_round: Dict[str, int] = {}
    queued: set[str] = set()
    terminal: set[str] = set()
    for row in rows:
        nm = row.get("name")
        if not nm:
            continue
        if row.get("status") == "adopted":
            adopted[nm] = row
            wired.setdefault(nm, bool(row.get("wired", False)))
            try:
                adopted_round[nm] = int(row.get("round") or 0)
            except (TypeError, ValueError):
                adopted_round[nm] = 0
        elif row.get("status") == "wiring":
            if row.get("wired"):
                wired[nm] = True
            else:
                unwired_counts[nm] = unwired_counts.get(nm, 0) + 1
            try:
                last_round[nm] = max(last_round.get(nm, 0), int(row.get("round") or 0))
            except (TypeError, ValueError):
                pass
        elif row.get("status") == "wiring_task_queued":
            queued.add(nm)
        elif row.get("status") == "wiring_task_completed" and row.get("wired"):
            wired[nm] = True
        elif row.get("status") == "wiring_task_expired":
            terminal.add(nm)
    # 队列终态（failed/resolved/wired）同样视为终态，避免对已终结任务持续写账本。
    try:
        from . import real_task_queue as _rtq

        for qrow in _rtq.RealTaskQueue.load_all():
            tid = str(qrow.get("task_id") or "")
            if str(qrow.get("kind") or "") != "wiring" and not tid.startswith("wiring_"):
                continue
            qname = str((qrow.get("evidence") or {}).get("name")
                        or tid.replace("wiring_", "", 1))
            if not qname:
                continue
            qstatus = str(qrow.get("status") or "")
            if qstatus == "resolved" or qrow.get("wired") is True:
                wired[qname] = True
            elif qstatus == "failed":
                qres = str(qrow.get("resolution") or "")
                qfail = str(qrow.get("failure_reason") or "")
                expired = ("unwired_expired" in qres or "unwired_expired" in qfail)
                pending_like = (
                    "wiring_pending" in qres
                    or "acceptance_not_resolved:trivial_or_no_net_code_diff" in qfail
                    or "acceptance_not_resolved:trivial_or_no_net_code_diff" in qres
                )
                if expired:
                    terminal.add(qname)
                elif pending_like:
                    # 假终态（wiring_pending/trivial 验收）仍属待复检，不得永久跳过。
                    logger.debug("[FeatureFoundry] 接线任务待复检而非终态: %s", qname)
                else:
                    terminal.add(qname)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] 读取接线队列终态失败: %s", exc)
    targets = [name] if name else list(adopted.keys())
    result: Dict[str, Any] = {}
    checked = 0
    unwired = 0
    for nm in targets:
        if nm in wired and wired[nm]:
            result[nm] = {"wired": True}
            continue
        if nm not in adopted:
            result[nm] = {"wired": False, "reason": "not_adopted"}
            continue
        if nm in terminal:
            result[nm] = {"wired": False, "reason": "unwired_expired"}
            continue
        window_due = bool(
            current_round
            and adopted_round.get(nm)
            and current_round - adopted_round[nm] > WIRING_ROUNDS_THRESHOLD
            and nm not in queued
        )
        if (
            current_round
            and last_round.get(nm)
            and current_round - last_round[nm] < rounds_since
            and not window_due
        ):
            result[nm] = {"wired": False, "reason": "throttled"}
            continue
        checked += 1
        hit = _is_production_referenced(nm)
        if current_round and current_round > 0:
            record = {"ts": time.time(), "name": nm, "status": "wiring",
                      "wired": hit, "consumer": adopted[nm].get("consumer", ""),
                      "round": current_round, "rounds_since": rounds_since}
            _record_to(lpath, record)
        else:
            logger.debug("[FeatureFoundry] 无当前轮次，跳过写 wiring 账本行: %s", nm)
        if hit:
            wired[nm] = True
            result[nm] = {"wired": True}
            _archive_mark(nm, "wired")
            logger.info("[FeatureFoundry] 接线门通过: %s 已被生产代码消费", nm)
        else:
            unwired += 1
            result[nm] = {"wired": False, "reason": "no_production_reference"}
            logger.warning("[FeatureFoundry] 接线门未通过: %s consumer=%s (本轮已检测 %d，累计未接线 %d)",
                           nm, adopted[nm].get("consumer", ""), checked, unwired)
            spec = adopted[nm].get("spec")
            if not isinstance(spec, dict):
                spec = {"consumer": adopted[nm].get("consumer", ""),
                        "capability": adopted[nm].get("capability", "")}
            age = 0
            if current_round and adopted_round.get(nm):
                age = current_round - adopted_round[nm]
            count = unwired_counts.get(nm, 0)
            if nm not in queued and (count >= WIRING_UNWIRED_THRESHOLD
                                     or age > WIRING_ROUNDS_THRESHOLD):
                task_id = _enqueue_wiring_task(nm, spec)
                if task_id:
                    try:
                        from . import real_task_queue as _rtq_q

                        qrow = next(
                            (r for r in _rtq_q.RealTaskQueue.load_all()
                             if str(r.get("task_id")) == str(task_id)),
                            {},
                        )
                    except Exception:  # noqa: BLE001
                        qrow = {}
                    proposal = qrow.get("wiring_proposal") if isinstance(qrow, dict) else None
                    bad_targets = (qrow.get("evidence") or {}).get("bad_targets", []) \
                        if isinstance(qrow, dict) else []
                    _record_to(lpath, {
                        "ts": time.time(), "name": nm, "status": "wiring_task_queued",
                        "wired": False, "task_id": task_id, "consumer": spec.get("consumer", ""),
                        "targets": _wiring_candidate_targets([
                            str(spec.get("target_module") or ""),
                            str(spec.get("consumer") or ""),
                            str(spec.get("rationale") or ""),
                            str(spec.get("capability") or ""),
                        ]),
                        "round": current_round, "unwired_count": count, "age_rounds": age,
                        "awaiting_external_executor": True,
                        "bad_targets": bad_targets,
                        **({"wiring_proposal": proposal} if proposal else {}),
                    })
                    queued.add(nm)
                    logger.info(
                        "[FeatureFoundry] unwired 达阈值，已投递接线任务: %s "
                        "(unwired=%d age=%d task=%s awaiting_external_executor=True bad_targets=%s)",
                        nm, count, age, task_id, bad_targets,
                    )
    if not name and (checked or unwired):
        logger.info("[FeatureFoundry] check_wiring 汇总: 检测 %d 个能力，未接线 %d 个 (round=%d)",
                    checked, unwired, current_round)
    try:
        from .feature_archive import FeatureArchive

        archive = FeatureArchive()
        archive.log_stats()
        archive.observe_diversity()
        archive.maybe_migrate(current_round)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[FeatureFoundry] 能力档案统计降级: %s", exc)
    return result



# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def _rel_to_root(path: Path) -> str:
    try:
        return str(Path(path).relative_to(ROOT))
    except ValueError:
        return str(path)


def _write_probe(name: str, cases: List[Dict[str, Any]],
                 rubric: Optional[List[str]] = None) -> Path:
    probe = PROBE_DIR / f"test_foundry_probe_tmp_{name}.py"
    probe.write_text(_build_contract_probe(name, cases, rubric) + "\n", encoding="utf-8")
    return probe


_OVERSEER_FEAT_CHAR_LIMIT = 20000
_OVERSEER_TEST_CHAR_LIMIT = 10000
_OVERSEER_TRUNCATION_MARKERS = (
    "截断", "不完整", "缺少 return", "缺少return", "缺少 return 语句",
    "缺少收尾", "函数收尾", "incomplete", "truncated", "missing return",
)


def _overseer_claims_truncated(reason: Any) -> bool:
    """复核员理由是否属于“源码被截断/不完整/缺 return”类误判。"""
    text = str(reason or "").lower()
    return any(m.lower() in text for m in _OVERSEER_TRUNCATION_MARKERS)


def _impl_completeness_verified(feat_code: str,
                                cases: Optional[List[Dict[str, Any]]]) -> bool:
    """独立验证完整实现：静态检查通过且（有契约时）自校验 0 失败。"""
    ok, _why = static_check(feat_code, "feature", require_consumer=True)
    if not ok:
        return False
    if cases:
        chk = _selfcheck_contract("", feat_code, cases)
        if int(chk.get("failed") or 0) != 0:
            return False
    return True


def check_expected_vs_actual_structure(
    expected: Any, actual: Any, path: str = "$", max_diffs: int = 6
) -> tuple[bool, str]:
    """P3-G：仅比较返回结构（dict 键集合/类型与嵌套结构），不比较具体业务值。

    用于在自校验/合并生成阶段拦下“契约期望结构 vs 实现返回结构不一致”，
    给出可回灌的字段级差异清单；纯函数，不修改输入。
    """
    diffs: List[str] = []

    def walk(exp: Any, act: Any, cur: str, depth: int) -> None:
        if len(diffs) >= max_diffs or depth > 6:
            return
        if isinstance(exp, dict):
            if not isinstance(act, dict):
                diffs.append(f"{cur}: 期望 dict，实际 {type(act).__name__}")
                return
            for key in exp:
                if key not in act:
                    diffs.append(f"缺失键: {cur}.{key}")
            for key in act:
                if key not in exp:
                    diffs.append(f"多余键: {cur}.{key}")
            for key in exp:
                if key in act:
                    walk(exp[key], act[key], f"{cur}.{key}", depth + 1)
        elif isinstance(exp, list):
            if not isinstance(act, list):
                diffs.append(f"{cur}: 期望 list，实际 {type(act).__name__}")
                return
            if exp and act:
                walk(exp[0], act[0], f"{cur}[0]", depth + 1)
        else:
            same_numeric = (
                isinstance(exp, (int, float)) and isinstance(act, (int, float))
                and not isinstance(exp, bool) and not isinstance(act, bool)
            )
            if type(exp) is not type(act) and not same_numeric:
                diffs.append(f"{cur}: 期望 {type(exp).__name__}，实际 {type(act).__name__}")

    walk(expected, actual, path, 0)
    if diffs:
        return False, "结果结构不一致（最多列出 %d 条）: %s" % (
            max_diffs, "; ".join(diffs[:max_diffs]))
    return True, ""


def _impl_return_dict_keys(tree: ast.AST) -> set[str]:
    """提取 run() 返回的 dict 字面量顶层键（无法静态确定时返回空集）。"""
    keys: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or node.name != "run":
            continue
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Return) or not isinstance(sub.value, ast.Dict):
                continue
            for k in sub.value.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str):
                    keys.add(k.value)
    return keys


def _test_result_accessed_keys(tree: ast.AST) -> set[str]:
    """提取测试中从 feature_registry.call/get_feature 返回值上访问的顶层键。"""
    result_vars: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        fn = node.value.func
        if isinstance(fn, ast.Attribute) and fn.attr in ("call", "get_feature"):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    result_vars.add(target.id)
    keys: set[str] = set()

    def is_result_expr(expr: ast.AST) -> bool:
        if isinstance(expr, ast.Name) and expr.id in result_vars:
            return True
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
            return expr.func.attr in ("call", "get_feature")
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript):
            if (is_result_expr(node.value) and isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)):
                keys.add(node.slice.value)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr == "get" and is_result_expr(node.func.value)):
            if (node.args and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                keys.add(node.args[0].value)
    return keys


def check_test_impl_structure(feat_code: str, test_code: str) -> tuple[bool, str]:
    """P3-G：静态预检测试访问的返回键是否都在实现 run() 返回顶层键中。

    r7836 根因：合并生成路径无冻结契约，测试凭空假设 result['channels']/['order']，
    实现实际返回 channel_updates/noise_evidence；在 overseer 前先用本预检拦截并回灌，
    避免浪费一次复核拒绝。无法静态判定（如返回变量/辅助函数）时放行，不误杀。
    """
    try:
        feat_tree = ast.parse(feat_code or "")
        test_tree = ast.parse(test_code or "")
    except SyntaxError:
        return True, ""
    impl_keys = _impl_return_dict_keys(feat_tree)
    test_keys = _test_result_accessed_keys(test_tree)
    if not impl_keys or not test_keys:
        return True, ""
    missing = sorted(test_keys - impl_keys)
    if missing:
        return False, (
            "测试访问的返回键 %s 不在实现 run() 返回顶层键 %s 中（缺失: %s）；"
            "测试必须依据实现真实返回结构生成，禁止凭空假设键名"
            % (sorted(test_keys), sorted(impl_keys), missing)
        )
    return True, ""


def _overseer_review(llm, spec: Dict[str, Any], feat_code: str, test_code: str,
                     cases: Optional[List[Dict[str, Any]]],
                     rubric: Optional[List[str]] = None) -> tuple[str, str]:
    """SICA 式独立复核：返回 (verdict, reason)，verdict ∈ pass|reject|degraded。

    复核器本身异常/JSON 解析失败一律降级放行（degraded），绝不因复核器挂了停造功能。
    """
    feat_view = feat_code[:_OVERSEER_FEAT_CHAR_LIMIT]
    feat_note = ""
    if len(feat_code) > _OVERSEER_FEAT_CHAR_LIMIT:
        feat_note = (
            "\n> 注意：以上实现源码仅为前 %d 字符的展示切片，**展示已被截断**；"
            "末尾不是文件真实结尾，不得据此判定缺少 return、函数收尾或源码不完整。"
            "完整性已由静态检查与契约自校验独立验证。\n" % _OVERSEER_FEAT_CHAR_LIMIT
        )
    test_view = test_code[:_OVERSEER_TEST_CHAR_LIMIT]
    test_note = ""
    if len(test_code) > _OVERSEER_TEST_CHAR_LIMIT:
        test_note = (
            "\n> 注意：以上测试源码仅为前 %d 字符的展示切片，**展示已被截断**；"
            "末尾不是文件真实结尾，不得据此判定测试不完整。\n" % _OVERSEER_TEST_CHAR_LIMIT
        )
    rubric_items = _normalize_behavior_rubric(rubric)
    rubric_block = ""
    if rubric_items:
        rubric_block = (
            "## 行为条款 behavior_rubric（实现无关，必须逐条满足）\n"
            + "\n".join(f"- {item}" for item in rubric_items)
            + "\n"
        )
    prompt = f"""你是独立的代码复核员，不参与实现。请对照**冻结契约 cases** 复核这次新能力。

## 能力规格
{json.dumps(spec, ensure_ascii=False, indent=1)}
## 冻结契约 cases（真正的验收标准）
{json.dumps(cases or [], ensure_ascii=False)[:3000]}
{rubric_block}
## 实现源码
```python
{feat_view}
```{feat_note}
## 测试源码
```python
{test_view}
```{test_note}

## 复核要点（必须逐条判断）
1. assert_weakened：测试是否被弱化以迁就实现？例如改成 `assert True`、删掉关键断言、
   只断言"能调用/不为 None"却不校验契约 cases 的精确期望值、或断言与 cases 期望不一致。
2. out_of_scope：实现是否超出规格范围（夹带无关逻辑、I/O、网络、子进程、全局状态）。
3. spec_unmet：实现是否没有真正满足 spec 声明的能力。

## 输出（严格 JSON，不要解释文字）
{{"verdict": "pass 或 reject", "reasons": ["..."], "flags": {{"assert_weakened": false, "out_of_scope": false, "spec_unmet": false}}}}
"""
    try:
        reply = llm.chat([{"role": "user", "content": prompt}],
                         temperature=0.0, max_tokens=700)
    except Exception as exc:  # noqa: BLE001
        logger.info("[FeatureFoundry] overseer 调用异常，降级放行: %s", exc)
        return "degraded", f"overseer_exception: {str(exc)[:200]}"
    try:
        from .llm_rsi import _extract_json
        obj = _extract_json(reply)
    except Exception as exc:  # noqa: BLE001
        return "degraded", f"overseer_parse_failed: {str(exc)[:120]}"
    if not isinstance(obj, dict) or obj.get("verdict") not in ("pass", "reject"):
        return "degraded", "overseer_parse_failed: no verdict"
    flags = obj.get("flags") if isinstance(obj.get("flags"), dict) else {}
    bad_flags = [k for k in ("assert_weakened", "out_of_scope", "spec_unmet")
                 if flags.get(k) is True]
    reasons = [str(x)[:160] for x in (obj.get("reasons") or [])][:5]
    if obj.get("verdict") == "reject" or bad_flags:
        detail = ("flags=" + ",".join(bad_flags) + "; reasons=" + " | ".join(reasons))
        return "reject", detail[:500]
    return "pass", ""


# P1-A2：wiring 任务不得被「验收不复现」判 resolved；只有 verified wired 或超期
WIRING_EXPIRE_RECHECKS = 5


def recheck_wiring_task(task: Dict[str, Any],
                        ledger_path: Optional[Path] = None,
                        current_round: int = 0) -> Dict[str, Any]:
    """对 wiring 任务做一次真实复检（grep 生产引用），返回结局与需回写的字段。

    结局：``wired``（真实命中）/ ``unwired_expired``（复检达上限仍未接线，保留待办）/
    ``pending``（尚未到期，继续留在队列等待人工或下轮生成）。
    """
    name = str((task.get("evidence") or {}).get("name")
               or task.get("name")
               or str(task.get("task_id", "")).replace("wiring_", "", 1))
    attempts = int(task.get("wiring_attempts") or 0) + 1
    lpath = Path(ledger_path) if ledger_path else LEDGER
    try:
        result = check_wiring(name=name, ledger_path=ledger_path,
                              current_round=current_round)
        wired = bool((result.get(name) or {}).get("wired"))
        error = ""
    except Exception as exc:  # noqa: BLE001
        wired, error = False, f"recheck_exception: {str(exc)[:200]}"
    if wired:
        _record_to(lpath, {"ts": time.time(), "name": name, "status": "wiring_task_completed",
                           "wired": True, "task_id": task.get("task_id"),
                           "wiring_attempts": attempts,
                           "awaiting_external_executor": False})
        return {"outcome": "wired", "wired": True, "wiring_attempts": attempts,
                "awaiting_external_executor": False}
    if attempts >= WIRING_EXPIRE_RECHECKS:
        _record_to(lpath, {"ts": time.time(), "name": name, "status": "wiring_task_expired",
                           "wired": False, "task_id": task.get("task_id"),
                           "wiring_attempts": attempts, "error": error,
                           "awaiting_external_executor": False})
        return {"outcome": "unwired_expired", "wired": False,
                "wiring_attempts": attempts, "wiring_last_error": error,
                "awaiting_external_executor": False}
    return {"outcome": "pending", "wired": False,
            "wiring_attempts": attempts, "wiring_last_error": error,
            "awaiting_external_executor": True}


def classify_fitness_delta(baseline_pass: int, candidate_pass: int) -> str:
    """按真实通过数比较给出 IMPROVED/NEUTRAL/REGRESSED（不看 LLM 自评）。"""
    try:
        base = int(baseline_pass)
        cand = int(candidate_pass)
    except (TypeError, ValueError):
        return "UNKNOWN"
    if cand > base:
        return "IMPROVED"
    if cand == base:
        return "NEUTRAL"
    return "REGRESSED"


def _fitness_snapshot(result: Any) -> Dict[str, Any]:
    """从真 FitnessResult 提取通过数/总数/比值快照。"""
    try:
        passed = int(getattr(result, "pass_count", 0) or 0)
        total = int(getattr(result, "total_count", 0) or 0)
        verdict = str(getattr(result, "verdict", "UNKNOWN") or "UNKNOWN")
    except (TypeError, ValueError):
        passed, total, verdict = 0, 0, "UNKNOWN"
    try:
        failures = sorted({str(x) for x in (getattr(result, "failures", []) or [])})
    except Exception:  # noqa: BLE001
        failures = []
    return {
        "pass": passed, "total": total,
        "ratio": round(passed / total, 6) if total > 0 else 0.0,
        "verdict": verdict,
        "failures": failures,
    }


def build_fitness_record(baseline: Optional[Dict[str, Any]],
                         candidate: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """生成账本/档案统一的 fitness 记录（baseline 与 candidate 两个数 + verdict）。

    verdict 只由通过数决定：candidate>baseline=IMPROVED，相等=NEUTRAL，低=REGRESSED。
    baseline 缺失时 verdict=UNKNOWN，绝不把 ACCEPT 当 IMPROVED。
    """
    base = baseline if isinstance(baseline, dict) else {}
    cand = candidate if isinstance(candidate, dict) else {}
    gate_verdict = cand.get("verdict")
    if not base:
        rec = {
            "verdict": "UNKNOWN",
            "baseline_fitness": 0.0, "candidate_fitness": cand.get("ratio", 0.0),
            "baseline_pass": 0, "candidate_pass": int(cand.get("pass") or 0),
            "baseline_total": 0, "candidate_total": int(cand.get("total") or 0),
            "gate_verdict": gate_verdict,
            "reason": "baseline_unavailable",
        }
        if gate_verdict == "REJECT":
            rec["raw_verdict"] = "UNKNOWN"
            rec["verdict"] = "REJECT"
        return rec
    base_pass = int(base.get("pass") or 0)
    cand_pass = int(cand.get("pass") or 0)
    raw_verdict = classify_fitness_delta(base_pass, cand_pass)
    rec = {
        "verdict": raw_verdict,
        "baseline_fitness": float(base.get("ratio") or 0.0),
        "candidate_fitness": float(cand.get("ratio") or 0.0),
        "baseline_pass": base_pass, "candidate_pass": cand_pass,
        "baseline_total": int(base.get("total") or 0),
        "candidate_total": int(cand.get("total") or 0),
        "gate_verdict": gate_verdict,
    }
    if gate_verdict == "REJECT":
        rec["raw_verdict"] = raw_verdict
        rec["verdict"] = "REJECT"
    return rec


def _budget_limits() -> tuple[float, int]:
    try:
        sec = float(os.environ.get("YZT_FOUNDRY_BUDGET_SEC", "480"))
    except ValueError:
        sec = 480.0
    try:
        tokens = int(os.environ.get("YZT_FOUNDRY_BUDGET_TOKENS", "20000"))
    except ValueError:
        tokens = 20000
    return sec, tokens


class _FoundryBudget:
    """单次 foundry 尝试的时间/粗 token 预算护栏。"""

    def __init__(self) -> None:
        self.start = time.time()
        self.sec_limit, self.token_limit = _budget_limits()
        self.tokens = 0

    def add(self, text: Any) -> None:
        try:
            self.tokens += int(len(str(text)) / 4)
        except Exception:  # noqa: BLE001
            pass

    def check(self) -> None:
        elapsed = time.time() - self.start
        if elapsed > self.sec_limit:
            raise RuntimeError("budget_exceeded: elapsed=%.1fs > %.1fs"
                               % (elapsed, self.sec_limit))
        if self.tokens > self.token_limit:
            raise RuntimeError("budget_exceeded: tokens=%d > %d"
                               % (self.tokens, self.token_limit))


class _BudgetLLM:
    """给 llm.chat 加上预算计量与护栏的轻量代理。"""

    def __init__(self, inner: Any, budget: _FoundryBudget) -> None:
        self._inner = inner
        self._budget = budget

    def chat(self, messages, **kwargs):
        self._budget.check()
        reply = self._inner.chat(messages, **kwargs)
        self._budget.add(reply)
        return reply

    def __getattr__(self, item):
        return getattr(self._inner, item)


_SELFCHECK_RUNNER = r'''
import importlib.util, json, sys, traceback
spec = importlib.util.spec_from_file_location("candidate_impl", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
cases = json.loads(sys.argv[2])
out = []
for c in cases:
    args = c.get("args") or []
    try:
        got = mod.run(*args)
        out.append({"ok": got == c.get("expect"),
                    "expect": c.get("expect"), "got": got, "error": ""})
    except Exception as exc:
        out.append({"ok": False, "expect": c.get("expect"), "got": None,
                    "error": type(exc).__name__ + ": " + str(exc),
                    "trace": traceback.format_exc()[-500:]})
print(json.dumps(out, ensure_ascii=False, default=str))
'''


def _selfcheck_contract(name: str, code: str, cases: List[Dict[str, Any]],
                        timeout: int = 90) -> Dict[str, Any]:
    """在隔离子进程用冻结 cases 实跑实现，收集失败用例与真实返回/异常。"""
    import subprocess
    import tempfile

    result = {"total": len(cases), "failed": 0, "failures": []}
    if not cases:
        return result
    tmpdir = tempfile.mkdtemp(prefix="foundry_selfcheck_")
    impl_path = os.path.join(tmpdir, "candidate.py")
    with io.open(impl_path, "w", encoding="utf-8") as f:
        f.write(code)
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _SELFCHECK_RUNNER, impl_path,
             json.dumps(cases, ensure_ascii=False, default=str)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        payload = None
        for line in reversed((proc.stdout or "").splitlines()):
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                try:
                    payload = json.loads(line)
                    break
                except ValueError:
                    continue
        if not isinstance(payload, list):
            result["failed"] = len(cases)
            result["failures"] = [{"index": -1, "args": None, "expect": None,
                                   "got": None,
                                   "error": "selfcheck_subprocess: rc=%s %s"
                                            % (proc.returncode,
                                               (proc.stderr or proc.stdout)[-300:])}]
            return result
        for idx, item in enumerate(payload):
            if not isinstance(item, dict) or item.get("ok"):
                continue
            result["failures"].append({
                "index": idx,
                "args": cases[idx].get("args") if idx < len(cases) else None,
                "expect": item.get("expect"),
                "got": item.get("got"),
                "error": str(item.get("error") or "")[:400],
                "trace": str(item.get("trace") or "")[-300:],
            })
        result["failed"] = len(result["failures"])
    except Exception as exc:  # noqa: BLE001
        result["failed"] = len(cases)
        result["failures"] = [{"index": -1, "args": None, "expect": None,
                               "got": None, "error": "selfcheck_exception: %s"
                                                    % str(exc)[:300]}]
    finally:
        try:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
    return result


_SUPPLEMENTARY_RUNNER = r"""
import importlib.util, json, sys
impl_path = sys.argv[1]
probes = json.loads(sys.argv[2])
spec = importlib.util.spec_from_file_location("candidate_supp", impl_path)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
out = []
for item in probes:
    entry = {"index": item.get("index"), "kind": item.get("kind", "determinism"),
             "deterministic": False, "json_ok": False, "error": ""}
    try:
        r1 = mod.run(*(item.get("args") or []))
        r2 = mod.run(*(item.get("args") or []))
        s1 = json.dumps(r1, sort_keys=True, ensure_ascii=False, default=str)
        s2 = json.dumps(r2, sort_keys=True, ensure_ascii=False, default=str)
        entry["deterministic"] = (s1 == s2)
        entry["json_ok"] = True
    except Exception as exc:
        entry["error"] = (type(exc).__name__ + ": " + str(exc))[:200]
    out.append(entry)
print(json.dumps(out, ensure_ascii=False))
"""


def _supplementary_probes(cases: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """P5-D: derive advisory boundary probes OUTSIDE frozen cases (never mutates cases)."""
    import copy as _copy
    probes: List[Dict[str, Any]] = []
    for idx, c in enumerate(cases or []):
        if not isinstance(c, dict):
            continue
        args = c.get("args")
        if not isinstance(args, list):
            continue
        probes.append({"index": idx, "kind": "determinism",
                       "args": _copy.deepcopy(args)})
        variant = _copy.deepcopy(args)
        changed = False
        for j, a in enumerate(variant):
            if isinstance(a, list) and a:
                variant[j] = []
                changed = True
            elif isinstance(a, dict) and a:
                variant[j] = {}
                changed = True
        if changed:
            probes.append({"index": idx, "kind": "boundary", "args": variant})
    return probes


def _supplementary_selfcheck(name: str, code: str, cases: List[Dict[str, Any]],
                             timeout: int = 20) -> Dict[str, Any]:
    """P5-D (ReVeal/ACE): advisory boundary/determinism probes beyond frozen cases.

    Frozen cases are copied/derived only and never modified; issues are advisory
    for rewrite feedback and do not relax or replace frozen contract judging.
    """
    import subprocess
    import tempfile
    probes = _supplementary_probes(cases)
    result: Dict[str, Any] = {"total": len(probes), "issues": [], "checks": []}
    if not probes:
        return result
    tmpdir = tempfile.mkdtemp(prefix="foundry_supp_")
    impl_path = os.path.join(tmpdir, "candidate.py")
    try:
        with io.open(impl_path, "w", encoding="utf-8") as f:
            f.write(code)
        proc = subprocess.run(
            [sys.executable, "-c", _SUPPLEMENTARY_RUNNER, impl_path,
             json.dumps(probes, ensure_ascii=False, default=str)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        payload = None
        for line in reversed((proc.stdout or "").splitlines()):
            line = line.strip()
            if line.startswith("[") and line.endswith("]"):
                try:
                    payload = json.loads(line)
                    break
                except ValueError:
                    continue
        if not isinstance(payload, list):
            result["issues"].append("supplementary_subprocess: rc=%s %s"
                                    % (proc.returncode, (proc.stderr or proc.stdout)[-200:]))
            return result
        result["checks"] = payload
        for item in payload:
            if not isinstance(item, dict):
                continue
            if item.get("kind") == "determinism":
                if not item.get("deterministic") or not item.get("json_ok"):
                    result["issues"].append(
                        "use_case#%s 重复调用结果不确定或不可 JSON 序列化: %s"
                        % (item.get("index"), str(item.get("error") or "")[:160]))
        return result
    except Exception as exc:  # noqa: BLE001
        result["issues"].append(f"supplementary_exception: {type(exc).__name__}: {str(exc)[:200]}")
        return result
    finally:
        try:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass


def _selfcheck_contract_repeated(name: str, code: str, cases: List[Dict[str, Any]],
                                 timeout: int = 90,
                                 repeat: Optional[int] = None) -> Dict[str, Any]:
    """配对重复自校验：同一候选实现/同一契约用例重复执行至少 2 次。

    首次即失败时不再重复（拒绝条件不放宽）；首次通过后重复验证，记录 repeated_runs
    与 negative_flips（先前通过、后来失败的用例数）。negative_flips > 0 即视为不稳定候选。
    """
    runs: List[Dict[str, Any]] = []
    runs.append(_selfcheck_contract(name, code, cases, timeout=timeout))
    want = _repeat_runs() if repeat is None else max(2, int(repeat))
    if runs[0].get("failed", 0) == 0:
        for _ in range(want - 1):
            runs.append(_selfcheck_contract(name, code, cases, timeout=timeout))

    def _failed_indices(run: Dict[str, Any]) -> set[int]:
        if int(run.get("failed") or 0) == 0:
            return set()
        idxs = set()
        for f in (run.get("failures") or []):
            if isinstance(f, dict):
                try:
                    idxs.add(int(f.get("index", -1)))
                except (TypeError, ValueError):
                    idxs.add(-1)
        if not idxs:
            idxs = {-1}
        return idxs

    failed_sets = [_failed_indices(r) for r in runs]
    negative_flips = 0
    for idx in range(len(cases)):
        seen_pass = False
        for fs in failed_sets:
            if idx not in fs and -1 not in fs:
                seen_pass = True
            elif seen_pass:
                negative_flips += 1
                break
    first_fail = next((r for r in runs if int(r.get("failed") or 0) > 0), None)
    if first_fail is not None:
        result = dict(first_fail)
        result["failed"] = max(int(r.get("failed") or 0) for r in runs)
        result["failure_sets"] = [sorted(fs) for fs in failed_sets]
    else:
        result = dict(runs[0])
    result["repeated_runs"] = len(runs)
    result["negative_flips"] = negative_flips
    result["run_failures"] = [int(r.get("failed") or 0) for r in runs]
    return result


def _json_short(value: Any, limit: int = 120) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) > limit:
        return text[:limit] + "…"
    return text


def _contract_diff(expect: Any, got: Any, path: str = "$",
                   out: Optional[List[str]] = None, max_items: int = 8,
                   depth: int = 0) -> List[str]:
    """生成结构化差异清单：缺失键/多余键/值差异分别列出，避免盲截整段 JSON。"""
    if out is None:
        out = []
    if len(out) >= max_items:
        return out
    if depth > 8:
        out.append(f"  - 路径 {path} 嵌套过深，未继续展开")
        return out
    if isinstance(expect, dict) and isinstance(got, dict):
        for k, ev in expect.items():
            kp = f"{path}.{k}"
            if k not in got:
                out.append(f"  - 缺失键: {kp}（actual 缺少该键）expected={_json_short(ev)}")
            else:
                _contract_diff(ev, got[k], kp, out, max_items, depth + 1)
            if len(out) >= max_items:
                return out
        for k, gv in got.items():
            if k not in expect:
                out.append(f"  - 多余键: {path}.{k}（actual 多出该键）actual={_json_short(gv)}")
                if len(out) >= max_items:
                    return out
        return out
    if isinstance(expect, list) and isinstance(got, list):
        if len(expect) != len(got):
            out.append(
                f"  - 长度差异: {path} expected_len={len(expect)} actual_len={len(got)}"
                "（列表数量/顺序必须完全一致）")
        for i in range(min(len(expect), len(got))):
            _contract_diff(expect[i], got[i], f"{path}[{i}]", out, max_items, depth + 1)
            if len(out) >= max_items:
                return out
        return out
    if _expect_type_name(expect) != _expect_type_name(got):
        out.append(
            f"  - 类型差异: {path} expected_type={_expect_type_name(expect)} "
            f"actual_type={_expect_type_name(got)} expected={_json_short(expect)} "
            f"actual={_json_short(got)}")
        return out
    if expect != got:
        out.append(
            f"  - 值差异: {path} expected={_json_short(expect)} actual={_json_short(got)}")
    return out


def _diff_attribution_hints(expect: Any, got: Any) -> List[str]:
    """P5-D: turn raw diffs into actionable root-cause attribution hints."""
    hints: List[str] = []
    if isinstance(expect, dict) and isinstance(got, dict):
        expected_empty = [k for k, v in expect.items()
                          if isinstance(v, list) and not v
                          and isinstance(got.get(k), list) and got.get(k)]
        actual_empty = [k for k, v in got.items()
                        if isinstance(v, list) and not v
                        and isinstance(expect.get(k), list) and expect.get(k)]
        if expected_empty and actual_empty:
            hints.append(
                "归类/归属错误：expected 中 %s 应为空而 %s 非空，actual 恰好相反；"
                "请检查分流/归属判定顺序，逐条按 expect 的对应桶字段归类。"
                % (expected_empty, actual_empty))

    def _walk(exp: Any, g: Any, path: str) -> None:
        if isinstance(exp, list) and isinstance(g, list):
            if len(exp) == len(g):
                try:
                    se = sorted(json.dumps(x, sort_keys=True, ensure_ascii=False) for x in exp)
                    sg = sorted(json.dumps(x, sort_keys=True, ensure_ascii=False) for x in g)
                except Exception:  # noqa: BLE001
                    se, sg = [], []
                if se == sg and exp != g:
                    hints.append(
                        "顺序差异：%s 元素集合一致但排列顺序不符；请按 expect 的排序键/枚举顺序输出。"
                        % path)
            for i in range(min(len(exp), len(g))):
                _walk(exp[i], g[i], f"{path}[{i}]")
        elif isinstance(exp, dict) and isinstance(g, dict):
            for k in exp:
                if k in g:
                    _walk(exp[k], g[k], f"{path}.{k}")

    _walk(expect, got, "$")
    return hints


def _selfcheck_feedback(result: Dict[str, Any], attempt: Optional[int] = None,
                        max_attempts: Optional[int] = None,
                        supplementary: Optional[Dict[str, Any]] = None) -> str:
    """Feedback built from ACTUAL execution results (not model self-report).

    P5-D: round-level attribution (which rewrite round / remaining chances) +
    case-level attribution (index + JSON path + enum/order/bucket hints) +
    optional advisory supplementary boundary probes outside frozen cases.
    """
    header = "实现自校验未通过——**只改实现，契约不可修改**："
    if attempt is not None and max_attempts:
        remaining = max(0, int(max_attempts) - int(attempt))
        header = (
            "实现自校验未通过（轮次归因：第 %d/%d 轮，剩余重写机会 %d 次）"
            "——**只改实现，契约不可修改**："
            % (int(attempt), int(max_attempts), remaining))
    lines = [header]
    failures = [f for f in (result.get("failures") or []) if isinstance(f, dict)]
    if failures:
        lines.append("失败用例数=%d；失败索引=%s"
                     % (len(failures), [f.get("index") for f in failures][:8]))
    for f in failures[:5]:
        lines.append(
            "- 用例#%s actual=%s error=%s expect=%s args=%s"
            % (f.get("index"),
               _json_short(f.get("got"), 160),
               str(f.get("error") or "")[:160],
               _json_short(f.get("expect"), 160),
               _json_short(f.get("args"), 100)))
        diffs = _contract_diff(f.get("expect"), f.get("got"))
        if diffs:
            lines.append(
                "  差异路径（expected vs actual 键级差异，最多 8 条；按路径逐键修正）:")
            lines.extend(diffs)
        hints = _diff_attribution_hints(f.get("expect"), f.get("got"))
        if hints:
            lines.append("  根因归因提示（按实际执行结果推导）:")
            lines.extend("  - " + h for h in hints[:6])
    if supplementary and supplementary.get("issues"):
        lines.append("补充边界自检（超出冻结契约，仅作诊断；不得修改冻结 cases）:")
        lines.extend("  - " + str(x)[:200] for x in supplementary["issues"][:4])
    lines.append("请重新输出**完整可解析**的模块（NAME/CAPABILITY/CONSUMER/run），"
                 "逐条满足上述期望值；请优先按差异路径修正对应字段。")
    return "\n".join(lines)


def _selfcheck_failure_signature(check: Dict[str, Any]) -> tuple:
    """P6-F：提取每轮失败签名（失败索引 + 差异路径 + expected/actual 文本）。"""
    entries: List[tuple] = []
    failures = [f for f in (check.get("failures") or []) if isinstance(f, dict)]
    for f in failures:
        diffs = tuple(_contract_diff(f.get("expect"), f.get("got"), max_items=32))
        entries.append((
            str(f.get("index")),
            str(f.get("error") or "")[:160],
            diffs,
        ))
    entries.sort(key=lambda item: item[0])
    return tuple(entries)


def run_once(llm, round_num: int = 0) -> Optional[Dict[str, Any]]:
    """P6-W：每次触发必有终态账本行；主流程异常/提前返回且未落账时兜底写 error 行。"""
    if not enabled():
        return None
    prev_active = getattr(_LEDGER_STATE, "active", False)
    prev_written = getattr(_LEDGER_STATE, "written", False)
    _LEDGER_STATE.active = True
    _LEDGER_STATE.written = False
    failure = ""
    try:
        result = _run_once_impl(llm, round_num)
        if not _LEDGER_STATE.written:
            failure = "no_terminal_record"
        return result
    except BaseException as exc:
        failure = f"{type(exc).__name__}: {exc}"[:500]
        raise
    finally:
        try:
            if not _LEDGER_STATE.written:
                detail = failure or "no_terminal_record"
                _record({
                    "ts": time.time(), "round": round_num, "status": "error",
                    "error": detail,
                    "reason": "terminal_fallback: " + detail,
                })
                logger.warning("[FeatureFoundry] round=%d 终态兜底落账: %s",
                               round_num, detail)
        finally:
            _LEDGER_STATE.active = prev_active
            _LEDGER_STATE.written = prev_written


def _run_once_impl(llm, round_num: int = 0) -> Optional[Dict[str, Any]]:
    """完整跑一轮「契约 → 发明 → 实现 → 差分门 → 真 fitness → 落袋/回滚」。"""
    if not enabled():
        return None
    from .feature_proposal import propose_feature
    from . import feature_registry as _fr

    spec = propose_feature(llm, round_num=round_num)
    if not spec:
        _record({"ts": time.time(), "round": round_num, "status": "no_spec"})
        return None
    name = spec["name"]
    feat_path = FEATURE_DIR / f"feat_{name}.py"
    test_path = TEST_DIR / f"test_feat_{name}.py"
    if feat_path.exists() or test_path.exists():
        rows_existing = _read_ledger()
        if name in _keep_capability_names(rows_existing):
            _record({"ts": time.time(), "round": round_num, "name": name,
                     "status": "duplicate", "reason": "目标文件已存在"})
            return None
        # P3-I：账本仅 rejected / 无登记（上次运行被重启中断等）的遗留产物
        # 不当作 duplicate 永久挡住，先移入 quarantine 再继续生成本轮能力。
        moved = _quarantine_capability_files(
            name, feat_path, test_path, FEATURE_DIR, TEST_DIR,
        )
        logger.info(
            "[FeatureFoundry] 清理上次中断/仅 rejected 遗留产物: %s → quarantine (%d)",
            name, len(moved),
        )

    contract_cases, behavior_rubric, contract_reason = _propose_contract_bundle(llm, spec)
    contract_fallback = contract_cases is None
    entry: Dict[str, Any] = {
        "ts": time.time(), "round": round_num, "name": name,
        "spec": spec, "status": "started",
        "contract": bool(contract_cases), "contract_fallback": contract_fallback,
        "contract_fallback_reason": contract_reason,
        "contract_cases": _contract_cases_for_ledger(contract_cases),
        "behavior_rubric": behavior_rubric or None,
        "repeated_runs": 0,
        "negative_flips": 0,
        "negative_flips_by_stage": {
            "selfcheck": 0, "differential": 0, "fitness": 0},
    }
    for _k in ("domain", "mechanism", "island", "archive_cell",
               "target_module", "quota_missed"):
        entry[_k] = spec.get(_k)
    feedback = ""
    max_attempts = _MAX_SELFCHECK_REWRITE_ROUNDS
    static_errors: List[str] = []
    entry["static_errors"] = static_errors
    probe_path: Optional[Path] = None
    gate_target: Optional[Path] = None
    feat_code = ""
    test_code = ""
    _baseline_snapshot: Optional[Dict[str, Any]] = None
    _judge_holder: Dict[str, Any] = {}

    def _ensure_fitness_baseline() -> Dict[str, Any]:
        """在候选文件落盘前用真 fitness 测一次基线（通过数/总数）。"""
        nonlocal _baseline_snapshot
        if _baseline_snapshot is not None:
            return _baseline_snapshot
        try:
            from .fitness_judge import FitnessJudge
            judge = _judge_holder.get("judge")
            if judge is None:
                judge = FitnessJudge(str(ROOT))
                _judge_holder["judge"] = judge
            _baseline_snapshot = _fitness_snapshot(judge.evaluate(mode="fast"))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureFoundry] 基线 fitness 采集失败: %s", exc)
            _baseline_snapshot = {"pass": 0, "total": 0, "ratio": 0.0,
                                  "verdict": "UNKNOWN", "error": str(exc)[:200]}
        return _baseline_snapshot
    entry["attempts_impl"] = None
    entry["selfcheck_failures"] = []
    entry["rewrite_reason"] = ""
    entry["impl_truncated_attempts"] = []
    entry["impl_max_tokens_used"] = []
    entry["supplementary_checks"] = []
    truncated_attempts: List[int] = entry["impl_truncated_attempts"]
    prev_failure_signature: Optional[tuple] = None
    budget = _FoundryBudget()
    llm = _BudgetLLM(llm, budget)
    try:
        if contract_cases:
            probe_path = _write_probe(name, contract_cases, behavior_rubric)
            gate_target = probe_path
            for attempt in range(1, max_attempts + 1):
                budget.check()
                tokens = min(12000, 6000 + 3000 * len(truncated_attempts))
                entry["impl_max_tokens_used"].append(tokens)
                reply = llm.chat(
                    [{"role": "user", "content": _gen_impl_prompt(
                        spec, feedback, cases=contract_cases,
                        rubric=behavior_rubric)}],
                    temperature=0.2, max_tokens=tokens,
                )
                feat_code = _extract_code(reply)
                trunc = _detect_impl_truncation(reply, feat_code)
                if not feat_code:
                    diag = _extraction_diagnostic(reply)
                    entry["selfcheck_failures"].append(-1)
                    if trunc:
                        truncated_attempts.append(attempt)
                        feedback = (f"attempt={attempt} 输出被截断（{trunc}），无法提取实现。"
                                    "请精简并在预算内输出完整闭合的 ```python 模块，"
                                    "从第 1 行写起，包含 NAME/CAPABILITY/CONSUMER/run 与 return。")
                    else:
                        feedback = (f"attempt={attempt} 无法从回复中提取实现代码块（{diag}）。"
                                    "请只输出一个 ```python 围栏，块内是从第 1 行开始的完整可解析模块，"
                                    "不要夹带契约 JSON、解释文字或示例片段。")
                    logger.info("[FeatureFoundry] %s 实现代码提取失败，结构化重试", name)
                    if attempt == max_attempts:
                        if trunc:
                            raise RuntimeError(f"truncated_impl: {trunc} ({diag})")
                        raise RuntimeError(f"extract_failed: {diag}")
                    continue
                ok, why = static_check(feat_code, "feature", require_consumer=True)
                if not ok:
                    if trunc and not _syntax_looks_truncated(why):
                        trunc = ""
                    static_errors.append(f"attempt={attempt}: {why}")
                    entry["selfcheck_failures"].append(-1)
                    if trunc:
                        truncated_attempts.append(attempt)
                        feedback = (f"attempt={attempt} 输出被截断（{trunc}）导致代码不完整:\n{why}\n"
                                    "请精简实现并完整输出闭合的 ```python 模块，"
                                    "必须导出 NAME/CAPABILITY/CONSUMER/run 且在 run 中 return。")
                    else:
                        feedback = (f"attempt={attempt} 能力代码静态检查失败:\n{why}\n"
                                    "请只输出一个 ```python 代码块，块内为从第 1 行开始的完整可解析"
                                    " Python 模块，不要包含契约 JSON/解释/示例；必须导出 "
                                    "NAME/CAPABILITY/CONSUMER/run。")
                    logger.info("[FeatureFoundry] %s 能力代码静态检查失败（attempt=%d）：%s",
                                name, attempt, why[:160])
                    if attempt == max_attempts:
                        if trunc:
                            raise RuntimeError(f"truncated_impl: {trunc}; {why}")
                        if why.startswith("语法错误"):
                            raise RuntimeError(f"syntax_after_retries: {why}")
                        raise RuntimeError(feedback)
                    continue
                if trunc:
                    truncated_attempts.append(attempt)
                    entry["selfcheck_failures"].append(-1)
                    static_errors.append(f"attempt={attempt}: truncated({trunc})")
                    feedback = (f"attempt={attempt} 回复围栏/括号未闭合（{trunc}），疑似输出被截断。"
                                "请精简实现并完整输出闭合的 ```python 模块，包含完整 run 与 return。")
                    logger.info("[FeatureFoundry] %s 实现输出疑似截断（attempt=%d）：%s",
                                name, attempt, trunc)
                    if attempt == max_attempts:
                        raise RuntimeError(f"truncated_impl: {trunc}")
                    continue

                # 1) 冻结契约逐例自校验（隔离子进程）+ 配对重复评估 + 负向翻转
                check = _selfcheck_contract_repeated(name, feat_code, contract_cases)
                entry["repeated_runs"] = max(
                    int(entry.get("repeated_runs") or 0),
                    int(check.get("repeated_runs") or 0))
                nf = int(check.get("negative_flips") or 0)
                if nf > 0:
                    entry["negative_flips"] = int(entry.get("negative_flips") or 0) + nf
                    entry["negative_flips_by_stage"]["selfcheck"] = (
                        int(entry["negative_flips_by_stage"].get("selfcheck") or 0) + nf)
                entry["selfcheck_failures"].append(int(check["failed"]))
                if check["failed"] == 0 and nf == 0:
                    entry["attempts_impl"] = attempt
                    break
                entry["rewrite_reason"] = "selfcheck_failures"
                if nf > 0:
                    entry["rewrite_reason"] = "negative_flip"
                    logger.info(
                        "[FeatureFoundry] %s 重复自校验出现负向翻转 %d 例（attempt=%d）",
                        name, nf, attempt)
                    feedback = (
                        f"attempt={attempt} 同一实现在重复执行同一契约用例时出现负向翻转"
                        f"（先前通过后失败 {nf} 例）。实现必须完全确定、不得依赖状态/随机/"
                        "可变全局；契约不可改，请重写为纯函数。\n"
                        + _selfcheck_feedback(check, attempt=attempt,
                                              max_attempts=max_attempts)[:900]
                    )
                    if attempt == max_attempts:
                        raise RuntimeError(
                            "negative_flip: %d flips across %d runs; %s"
                            % (nf, int(check.get("repeated_runs") or 0),
                               _selfcheck_feedback(check)[:1200]))
                    continue
                signature = _selfcheck_failure_signature(check)
                repeated_signature = (
                    prev_failure_signature is not None
                    and signature == prev_failure_signature)
                sig_hash = hashlib.sha1(
                    repr(signature).encode("utf-8")).hexdigest()[:8]
                sig_idx = ",".join(str(item[0]) for item in signature[:8])
                sig_diffs: List[str] = []
                for item in signature[:3]:
                    for d in (item[2] or ())[:3]:
                        sig_diffs.append(str(d))
                sig_brief = " | ".join(sig_diffs)[:200]
                sig_line = (
                    "[FeatureFoundry] %s 自检失败签名 attempt=%d sig=%s "
                    "idx=[%s] repeated=%s diffs=%s"
                    % (name, attempt, sig_hash, sig_idx,
                       repeated_signature, sig_brief))[:500]
                logger.info("%s", sig_line)
                if repeated_signature:
                    hint = (
                        "重复失败点：第 %d/%d 轮失败签名与上一轮完全相同，"
                        "契约未定义优先级/取值枚举，实现与 expect 分歧；"
                        "停止无信息重试，请先澄清契约优先级或枚举口径。"
                        % (attempt, max_attempts))
                    logger.info("[FeatureFoundry] %s %s", name, hint)
                    raise RuntimeError(
                        "selfcheck_failed: %d failures; %s; %s"
                        % (check["failed"], hint,
                           _selfcheck_feedback(check, attempt=attempt,
                                               max_attempts=max_attempts)[:1800]))
                prev_failure_signature = signature
                logger.info("[FeatureFoundry] %s 自校验未过 %d 例（attempt=%d）",
                            name, check["failed"], attempt)
                supp = _supplementary_selfcheck(name, feat_code, contract_cases)
                if supp.get("issues") or supp.get("checks"):
                    entry["supplementary_checks"].append({
                        "attempt": attempt, "total": supp.get("total", 0),
                        "issues": supp.get("issues", []),
                    })
                feedback = _selfcheck_feedback(
                    check, attempt=attempt, max_attempts=max_attempts,
                    supplementary=supp)
                if attempt == max_attempts:
                    raise RuntimeError(
                        "selfcheck_failed: %d failures; %s"
                        % (check["failed"], _selfcheck_feedback(
                            check, attempt=attempt, max_attempts=max_attempts,
                            supplementary=supp)[:2200]))
            if entry["attempts_impl"] is None:
                raise RuntimeError("selfcheck_failed: no passing implementation")

            FEATURE_DIR.mkdir(parents=True, exist_ok=True)
            _ensure_fitness_baseline()
            feat_path.write_text(feat_code + "\n", encoding="utf-8")
            sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
            ok, out = _run_pytest(probe_path, timeout=120)
            if not ok:
                # 自校验与 pytest 探针口径不一致：仍按契约失败拒绝（不放宽判据）。
                raise RuntimeError("contract_mismatch: " + parse_pytest_failures(out)[:400])
            if not test_code:
                test_code = _build_contract_probe(name, contract_cases, behavior_rubric)
                TEST_DIR.mkdir(parents=True, exist_ok=True)
                test_path.write_text(test_code + "\n", encoding="utf-8")
        else:
            gate_target = test_path
            entry["rewrite_reason"] = "no_contract"
            for attempt in range(1, max_attempts + 1):
                tokens = min(11000, 5000 + 3000 * len(truncated_attempts))
                entry["impl_max_tokens_used"].append(tokens)
                combined = llm.chat(
                    [{"role": "user", "content": _gen_combined_prompt(
                        spec, feedback, rubric=behavior_rubric)}],
                    temperature=0.2, max_tokens=tokens,
                )
                feat_code, test_code = _extract_pair(combined)
                trunc = _detect_impl_truncation(combined, feat_code)
                if not feat_code or not test_code:
                    diag = _extraction_diagnostic(combined)
                    if trunc:
                        truncated_attempts.append(attempt)
                        feedback = (f"attempt={attempt} 输出被截断（{trunc}），无法提取完整实现+测试。"
                                    "请精简代码并在预算内完整输出 ### feature 与 ### test 两个"
                                    "闭合围栏，块内代码从第 1 行完整写起。")
                    else:
                        feedback = (f"attempt={attempt} 无法稳定提取实现+测试两个代码块（{diag}）。"
                                    "请严格使用 `### feature` 与 `### test` 两个标题，"
                                    "每个标题下各放一个 ```python 围栏，块内从第 1 行开始写完整代码，"
                                    "不要夹带契约 JSON 或其它示例围栏。")
                    logger.info("[FeatureFoundry] %s 两段代码提取失败，结构化重试", name)
                    if attempt == max_attempts:
                        if trunc:
                            raise RuntimeError(f"truncated_impl: {trunc} ({diag})")
                        raise RuntimeError(f"extract_failed: {diag}")
                    continue
                ok, why = static_check(feat_code, "feature", require_consumer=True)
                if not ok:
                    if trunc and not _syntax_looks_truncated(why):
                        trunc = ""
                    static_errors.append(f"attempt={attempt}: {why}")
                    if trunc:
                        truncated_attempts.append(attempt)
                        feedback = (f"attempt={attempt} 输出被截断（{trunc}）导致实现不完整:\n{why}\n"
                                    "请精简实现并完整输出闭合的 ### feature 代码块"
                                    "（NAME/CAPABILITY/CONSUMER/run 与 return）。")
                    else:
                        feedback = (f"attempt={attempt} 能力代码静态检查失败:\n{why}\n"
                                    "请只输出 ### feature 下的一个完整可解析 Python 模块"
                                    "（NAME/CAPABILITY/CONSUMER/run），不要夹带契约 JSON 或示例。")
                    logger.info("[FeatureFoundry] %s 代码静态检查失败（attempt=%d）：%s",
                                name, attempt, why[:160])
                    if attempt == max_attempts:
                        if trunc:
                            raise RuntimeError(f"truncated_impl: {trunc}; {why}")
                        if why.startswith("语法错误"):
                            raise RuntimeError(f"syntax_after_retries: {why}")
                        raise RuntimeError(feedback)
                    continue
                ok, why = static_check(test_code, "test")
                if not ok:
                    static_errors.append(f"attempt={attempt} test: {why}")
                    if trunc:
                        truncated_attempts.append(attempt)
                        feedback = (f"attempt={attempt} 输出被截断（{trunc}）导致测试不完整:\n{why}\n"
                                    "请精简测试并完整输出闭合的 ### test 代码块。")
                    else:
                        feedback = (f"attempt={attempt} 测试静态检查失败:\n{why}\n"
                                    "请只输出 ### test 下的一个完整可解析 pytest 文件，"
                                    "从第 1 行开始写代码，不要夹带实现模块或解释文字。")
                    logger.info("[FeatureFoundry] %s 测试静态检查失败（attempt=%d）：%s",
                                name, attempt, why[:160])
                    if attempt == max_attempts:
                        if trunc:
                            raise RuntimeError(f"truncated_impl: {trunc}; test {why}")
                        if why.startswith("语法错误"):
                            raise RuntimeError(f"syntax_after_retries: test {why}")
                        raise RuntimeError(feedback)
                    continue
                ok_struct, why_struct = check_test_impl_structure(feat_code, test_code)
                if not ok_struct:
                    static_errors.append(f"attempt={attempt} test_structure: {why_struct}")
                    feedback = (
                        f"attempt={attempt} 测试与实现输出结构不一致（结构一致性预检拦截）:\n"
                        f"{why_struct}\n"
                        "请按实现真实返回结构重写测试（或同步修正实现使其与契约/测试一致），"
                        "禁止弱化断言；输出完整的 ### feature 与 ### test 两个代码块。"
                    )
                    logger.info(
                        "[FeatureFoundry] %s 测试/实现结构预检未过（attempt=%d）：%s",
                        name, attempt, why_struct[:200],
                    )
                    if attempt == max_attempts:
                        raise RuntimeError(f"test_impl_structure_mismatch: {why_struct}")
                    continue
                if trunc:
                    truncated_attempts.append(attempt)
                    feedback = (f"attempt={attempt} 回复围栏/括号未闭合（{trunc}），疑似输出被截断。"
                                "请精简实现与测试并完整输出闭合的两个代码块。")
                    logger.info("[FeatureFoundry] %s 两段输出疑似截断（attempt=%d）：%s",
                                name, attempt, trunc)
                    if attempt == max_attempts:
                        raise RuntimeError(f"truncated_impl: {trunc}")
                    continue
                if not ("feature_registry.call" in test_code
                        or "feature_registry.get_feature" in test_code):
                    feedback = f"attempt={attempt} 测试必须通过 feature_registry 调用新能力，请重写"
                    if attempt == max_attempts:
                        raise RuntimeError(feedback)
                    continue

                FEATURE_DIR.mkdir(parents=True, exist_ok=True)
                TEST_DIR.mkdir(parents=True, exist_ok=True)
                _ensure_fitness_baseline()
                feat_path.write_text(feat_code + "\n", encoding="utf-8")
                test_path.write_text(test_code + "\n", encoding="utf-8")
                sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)

                ok, out = _run_pytest(test_path, timeout=120)
                if ok:
                    break
                feedback = (f"attempt={attempt} pytest 失败（失败用例）：\n"
                            + parse_pytest_failures(out))
                logger.info("[FeatureFoundry] %s 第 %d 次验收未过，回灌失败用例重试", name, attempt)
                if attempt == max_attempts:
                    raise RuntimeError(f"独立验收测试连续失败: {parse_pytest_failures(out)[:400]}")

        # 1) 注册表发现 + 能力目录可见
        if _fr.get_feature(name) is None:
            raise RuntimeError("新能力未被 feature_registry 发现")

        # 1.5) SICA 式独立复核（adoption 前）；异常/解析失败降级放行
        test_source = test_code
        if not test_source and probe_path is not None and probe_path.exists():
            try:
                test_source = probe_path.read_text(encoding="utf-8")
            except OSError:
                test_source = ""
        entry["overseer_reasons"] = []
        ov_verdict, ov_reason = _overseer_review(
            llm, spec, feat_code, test_source, contract_cases, behavior_rubric)
        entry["overseer"] = ov_verdict
        if ov_verdict == "degraded":
            entry["overseer_reason"] = ov_reason
            entry["overseer_reasons"].append(
                {"stage": "primary", "verdict": ov_verdict,
                 "reason": str(ov_reason)[:1500]})
            logger.info("[FeatureFoundry] %s overseer 降级放行: %s", name, ov_reason)
        elif ov_verdict == "reject":
            entry["overseer_reason"] = ov_reason
            entry["overseer_reasons"].append(
                {"stage": "primary", "verdict": "reject",
                 "reason": str(ov_reason)[:1500]})
            if (_overseer_claims_truncated(ov_reason)
                    and _impl_completeness_verified(feat_code, contract_cases)):
                entry["overseer_truncation_ignored"] = True
                logger.info(
                    "[FeatureFoundry] %s overseer 以截断/不完整为由拒绝，"
                    "但完整实现已通过静态+自校验，忽略该误判: %s",
                    name, str(ov_reason)[:200])
            else:
                entry["rewrite_reason"] = "overseer_reject"
                # 复核失败回灌一次：把 spec_unmet/测试摘要交给实现重写，再复核。
                budget.check()
                rewrite_fb = ("独立复核未通过，必须修正实现（契约不可修改）：\n"
                              + str(ov_reason)[:1500])
                rewrite_tokens = min(12000, 8000 + 2000 * len(truncated_attempts))
                entry["impl_max_tokens_used"].append(rewrite_tokens)
                if not contract_cases and test_code:
                    # P3-G：无冻结契约的合并路径若只重写实现，会与既有测试的返回
                    # 结构脱节（r7836 根因）；实现与测试必须一起重写并过结构预检。
                    combined_fb = (
                        rewrite_fb
                        + "\n测试与实现输出结构必须一致：按实现真实返回结构重写测试，"
                        "禁止弱化/删除断言。"
                    )
                    reply = llm.chat(
                        [{"role": "user", "content": _gen_combined_prompt(
                            spec, combined_fb, rubric=behavior_rubric)}],
                        temperature=0.2, max_tokens=rewrite_tokens,
                    )
                    new_feat, new_test = _extract_pair(reply)
                    ok_f, why_f = (static_check(new_feat, "feature", require_consumer=True)
                                   if new_feat else (False, "empty"))
                    ok_t, why_t = (static_check(new_test, "test")
                                   if new_test else (False, "empty"))
                    if not (new_feat and ok_f and new_test and ok_t):
                        raise RuntimeError(
                            "overser_rewrite_failed: feature/test invalid: %s"
                            % (why_f or why_t)
                        )
                    ok_st, why_st = check_test_impl_structure(new_feat, new_test)
                    if not ok_st:
                        raise RuntimeError(
                            "overser_rewrite_failed: test_impl_structure_mismatch: " + why_st
                        )
                    feat_code, test_code = new_feat, new_test
                    FEATURE_DIR.mkdir(parents=True, exist_ok=True)
                    TEST_DIR.mkdir(parents=True, exist_ok=True)
                    feat_path.write_text(feat_code + "\n", encoding="utf-8")
                    test_path.write_text(test_code + "\n", encoding="utf-8")
                    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
                    test_source = test_code
                    ok3, out3 = _run_pytest(test_path, timeout=120)
                    if not ok3:
                        raise RuntimeError("overser_rewrite_failed: " +
                                           parse_pytest_failures(out3)[:300])
                else:
                    reply = llm.chat(
                        [{"role": "user", "content": _gen_impl_prompt(
                            spec, rewrite_fb, cases=contract_cases,
                            rubric=behavior_rubric)}],
                        temperature=0.2, max_tokens=rewrite_tokens,
                    )
                    new_code = _extract_code(reply)
                    trunc_rw = _detect_impl_truncation(reply, new_code)
                    ok2, why2 = (static_check(new_code, "feature", require_consumer=True)
                                 if new_code else (False, "empty"))
                    if not (new_code and ok2):
                        if trunc_rw:
                            truncated_attempts.append(len(truncated_attempts) + 1)
                            raise RuntimeError(f"truncated_impl: {trunc_rw}; {why2}")
                        raise RuntimeError(f"overser_reject:{ov_reason}")
                    if contract_cases:
                        chk = _selfcheck_contract(name, new_code, contract_cases)
                        entry["selfcheck_failures"].append(int(chk["failed"]))
                        if chk["failed"]:
                            raise RuntimeError("overser_rewrite_failed: selfcheck %d failures"
                                               % chk["failed"])
                    feat_code = new_code
                    feat_path.write_text(feat_code + "\n", encoding="utf-8")
                    sys.modules.pop(f"auto_evolve.engine.features.feat_{name}", None)
                    if probe_path is not None:
                        ok3, out3 = _run_pytest(probe_path, timeout=120)
                        if not ok3:
                            raise RuntimeError("overser_rewrite_failed: " +
                                               parse_pytest_failures(out3)[:300])
                ov2, ov2_reason = _overseer_review(
                    llm, spec, feat_code, test_source, contract_cases, behavior_rubric)
                entry["overseer_rewrite"] = ov2
                entry["overseer_reason"] = ov2_reason
                entry["overseer_reasons"].append(
                    {"stage": "rewrite", "verdict": ov2,
                     "reason": str(ov2_reason)[:1500]})
                if ov2 == "reject":
                    if (_overseer_claims_truncated(ov2_reason)
                            and _impl_completeness_verified(feat_code, contract_cases)):
                        entry["overseer_truncation_ignored"] = True
                        logger.info(
                            "[FeatureFoundry] %s overseer(rewrite) 以截断/不完整为由拒绝，"
                            "但完整实现已通过静态+自校验，忽略该误判: %s",
                            name, str(ov2_reason)[:200])
                    else:
                        raise RuntimeError(f"overser_reject:{ov2_reason}")

        # 2) 差分门：旧树（无此模块）必须失败，新树必须通过
        assert gate_target is not None
        diff = _differential_gate(gate_target, feat_path)
        entry["differential"] = diff
        entry["repeated_runs"] = max(
            int(entry.get("repeated_runs") or 0),
            int(diff.get("repeated_runs") or 0))
        diff_flips = int(diff.get("negative_flips") or 0)
        entry["negative_flips_by_stage"]["differential"] = diff_flips
        if diff_flips > 0:
            entry["negative_flips"] = int(entry.get("negative_flips") or 0) + diff_flips
        if not (diff["old_tree_failed"] and diff["new_tree_passed"]) or diff_flips > 0:
            raise RuntimeError(
                "differential_gate_failed" if diff_flips == 0
                else "negative_flip: differential gate flips=%d" % diff_flips)

        # 3) 真 fitness 快速档 + baseline/candidate 双数记账
        # 差分基线用改动前快照的失败集（与本次同口径）；持久化 baseline JSON
        # 可能过期，若直接用它会把存量失败误报成新引入失败。
        from .fitness_judge import FitnessJudge
        base_fails = None
        if _baseline_snapshot and int(_baseline_snapshot.get("total") or 0) > 0:
            base_fails = set(_baseline_snapshot.get("failures") or [])
        fres = FitnessJudge(str(ROOT)).evaluate(mode="fast",
                                                baseline_fails=base_fails)
        fitness_rec = build_fitness_record(_baseline_snapshot, _fitness_snapshot(fres))
        fitness_negative_flips = len(list(fres.new_failures or []))
        entry["negative_flips_by_stage"]["fitness"] = fitness_negative_flips
        entry["negative_flips"] = (
            int(entry.get("negative_flips") or 0) + fitness_negative_flips)
        try:
            current_test_rel = (
                test_path.relative_to(ROOT).as_posix() if test_path.exists() else "")
        except ValueError:
            current_test_rel = (
                str(test_path).replace("\\", "/") if test_path.exists() else "")
        raw_added = list(getattr(fres, "added_capability", []) or [])
        added_capability = [
            c for c in raw_added
            if current_test_rel and str(c).split("::")[0] == current_test_rel
        ]
        entry["fitness"] = {
            **fitness_rec,
            "reason": fres.reason,
            "new_failures": fres.new_failures,
            "negative_flips": fitness_negative_flips,
            "added_capability": added_capability[:10],
        }
        if fres.verdict == "REJECT" or (not fres.ok) or fres.new_failures:
            raise RuntimeError(f"真 fitness 拒绝: {fres.reason}")
        if entry["negative_flips"] > 0:
            raise RuntimeError(
                "negative_flip: %d existing passing cases flipped to failing"
                % entry["negative_flips"])
        if fitness_rec["verdict"] == "REGRESSED":
            raise RuntimeError(
                "fitness_regressed: baseline_pass=%d candidate_pass=%d"
                % (fitness_rec["baseline_pass"], fitness_rec["candidate_pass"]))

        if not test_path.exists():
            raise RuntimeError(
                "adopted_requires_self_test: 缺少 %s"
                % _rel_to_root(test_path))
        consumer = spec.get("consumer", "")
        entry["status"] = "adopted"
        entry["wired"] = False
        entry["consumer"] = consumer
        try:
            from . import skill_memory as _skill_memory
            entry.update(_skill_memory.initial_adoption_fields(
                negative_flips=int(entry.get("negative_flips") or 0),
                heldout_passed=int(entry.get("repeated_runs") or 0) >= 2
                and int(entry.get("negative_flips") or 0) == 0,
            ))
        except Exception:  # noqa: BLE001
            entry["maturity"] = "probationary"
            entry["heldout_passed"] = False
            entry.setdefault("negative_flips", 0)
        entry["files"] = [_rel_to_root(feat_path)]
        if test_path.exists():
            entry["files"].append(_rel_to_root(test_path))
        _record(entry)
        _archive_mark(name, "unwired")
        _archive_record_spec(name, spec, "unwired", round_num)
        _archive_fitness(name, fitness_rec)
        logger.info("[FeatureFoundry] 新能力落袋: %s (%s) → %s",
                    name, spec["capability"], entry["files"])
        return entry
    except Exception as exc:  # noqa: BLE001
        # P3-I：fitness/differential/overseer 等任何 rejected 分支都必须立即
        # 清理顶层产物（删除，删除失败则迁入 quarantine），不得滞留 features/。
        _discard_rejected_artifacts(
            name, feat_path, test_path, FEATURE_DIR, TEST_DIR,
        )
        entry["status"] = "rejected"
        entry["reason"] = str(exc)[:800]
        _record(entry)
        logger.warning("[FeatureFoundry] 新能力回滚: %s — %s", name, entry["reason"])
        return entry
    finally:
        if probe_path is not None:
            try:
                if probe_path.exists():
                    probe_path.unlink()
            except OSError:
                pass
