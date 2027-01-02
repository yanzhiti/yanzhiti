# -*- coding: utf-8 -*-
"""真实代码缺陷观测源（替代 --inject-simulated）。

2027-01-02 低效根因：生产守护注入固定 6 条模拟外部工具故障
（search_documents/fetch_webpage/parse_json/send_email），连续 306 轮
Step1 观测数相同；验收门却要求真实 .py diff，导致 70.9% 轮次空烧 LLM
反思后被 0.0s 快筛全部短路，主循环 0 采纳。

本模块从**当前真实源码**确定性提取可落地、可复验的代码缺陷：

1. syntax_error      — compile() 失败（精确行号，零误报）
2. bare_except       — 裸 `except:` 吞掉所有异常
3. silent_except     — `except ...: pass` 静默吞异常
4. empty_stub        — 公开函数体仅 pass/...（未实现存根，排除 abstract/protocol）
5. import_error      — pytest --collect-only 捕获的真实导入/收集失败
6. meta_gap          — 二阶自审未解决且指向真实允许 .py 的元发现

每条缺陷自带：
- file：可自改白名单中的真实 .py 相对路径（可直接成为提案 target）
- defect_id：稳定指纹（修好后自动从观测流消失，观测不再停滞）
- verifier：确定性复验方式，由 verify_defect() 执行

verify_defect() 是 DGM 多候选分支的 RLVR 奖励信号：**只读源码复验**，
不依赖 LLM 自评、不读测试断言、不可通过改测试作弊。全部 no_raise。
"""
from __future__ import annotations

import ast
import hashlib
import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger("yzt.engine.code_defect_observer")

#: 每轮最多输出的缺陷观测条数（给多候选与反思留出预算）
DEFAULT_MAX_DEFECTS = 12
#: pytest 收集扫描超时（秒）
COLLECT_TIMEOUT = 20.0

_SIMULATED_TOOLS = frozenset({
    "search_documents", "fetch_webpage", "parse_json", "send_email",
})


def _default_allowed_files() -> list[str]:
    """复用自改白名单单一真源；失败时保守返回空列表。"""
    try:
        from .llm_rsi import _self_modifiable_files_for_prompt
        return list(_self_modifiable_files_for_prompt() or [])
    except Exception as exc:  # noqa: BLE001
        logger.debug("获取可自改文件清单失败: %s", exc)
        return []


def _make_defect(
    *,
    kind: str,
    file: str,
    line: int,
    detail: str,
    severity: float,
    verifier: str,
    extra: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    rel = str(file).replace("\\", "/")
    fingerprint = hashlib.sha1(
        f"{kind}|{rel}|{line}|{detail.strip()[:200]}".encode("utf-8")
    ).hexdigest()[:12]
    row: dict[str, Any] = {
        "source": "code_defect",
        "kind": kind,
        "defect_id": f"{kind}-{fingerprint}",
        "file": rel,
        "line": int(line or 0),
        "detail": detail[:400],
        "severity": float(severity),
        "verifier": verifier,
        "priority": float(severity),
    }
    if extra:
        row.update(extra)
    return row


def _is_stub_body(body: list[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    node = body[0]
    if isinstance(node, ast.Pass):
        return True
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
        return node.value.value is Ellipsis
    return False


def _handler_covers_line(node: ast.ExceptHandler, line: int) -> bool:
    """except 分支是否覆盖缺陷登记的行号（±2 行容差）。

    2027-01-02 修正：此前 silent_except/bare_except 的复验是全文件判定，
    文件里任意一处同类缺陷都会让「已修复的这条」拿不到奖励（档案里
    compiled=True 但 verifier_passed 恒 False 的根因之一）。行号<=0 时
    退回全文件判定，保持对无行号缺陷的兼容。
    """
    if line <= 0:
        return True
    start = int(getattr(node, "lineno", 0) or 0)
    end = int(getattr(node, "end_lineno", start) or start)
    return start - 2 <= line <= end + 2


def scan_source_defects(
    backend_root: str | Path,
    allowed_files: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """对允许修改的源码做编译 + AST 静态缺陷扫描（纯本地，通常 <1s）。"""
    root = Path(backend_root)
    files = sorted({str(f).replace("\\", "/") for f in (
        allowed_files if allowed_files is not None else _default_allowed_files()
    )})
    defects: list[dict[str, Any]] = []
    for rel in files:
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            tree = compile(text, rel, "exec")
        except SyntaxError as exc:
            defects.append(_make_defect(
                kind="syntax_error", file=rel, line=int(exc.lineno or 0),
                detail=f"SyntaxError: {exc.msg}", severity=0.95,
                verifier=f"py_compile:{rel}",
            ))
            continue
        except Exception as exc:  # noqa: BLE001
            defects.append(_make_defect(
                kind="syntax_error", file=rel, line=0,
                detail=f"{type(exc).__name__}: {exc}", severity=0.95,
                verifier=f"py_compile:{rel}",
            ))
            continue
        try:
            ast_tree = ast.parse(text, filename=rel)
        except Exception:  # noqa: BLE001 - compile 已过，理论上不会到这里
            continue
        is_protocol = "protocol" in rel.lower() or "abc" in Path(rel).name.lower()
        for node in ast.walk(ast_tree):
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                defects.append(_make_defect(
                    kind="bare_except", file=rel,
                    line=int(getattr(node, "lineno", 0)),
                    detail="裸 except: 会吞掉 KeyboardInterrupt/SystemExit 等所有异常",
                    severity=0.65, verifier=f"ast:bare_except:{rel}",
                ))
            elif isinstance(node, ast.ExceptHandler) and _is_stub_body(node.body):
                defects.append(_make_defect(
                    kind="silent_except", file=rel,
                    line=int(getattr(node, "lineno", 0)),
                    detail="except 分支仅 pass/...，异常被静默吞掉且无诊断",
                    severity=0.55, verifier=f"ast:silent_except:{rel}",
                ))
            elif (not is_protocol and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                  and not node.name.startswith("_")
                  and _is_stub_body(node.body)):
                deco_names = [
                    (d.id if isinstance(d, ast.Name) else
                     (d.attr if isinstance(d, ast.Attribute) else ""))
                    for d in node.decorator_list
                ]
                if any(d in ("abstractmethod", "overload", "abstractproperty") for d in deco_names):
                    continue
                defects.append(_make_defect(
                    kind="empty_stub", file=rel,
                    line=int(getattr(node, "lineno", 0)),
                    detail=f"公开函数 {node.name}() 仅有 pass/... 未实现存根",
                    severity=0.45, verifier=f"ast:empty_stub:{rel}:{node.name}",
                ))
        # 每文件同类缺陷最多记 2 条，避免大文件淹没其他缺陷
        by_kind: dict[str, int] = {}
        kept = []
        for d in defects:
            if d["file"] != rel:
                kept.append(d)
                continue
            n = by_kind.get(d["kind"], 0)
            if n < 2:
                by_kind[d["kind"]] = n + 1
                kept.append(d)
        defects = kept
    return defects


def _pytest_python(backend_root: Path) -> list[str]:
    venv = backend_root / ".venv" / "Scripts" / "python.exe"
    if venv.is_file():
        return [str(venv), "-m", "pytest"]
    return [sys.executable, "-m", "pytest"]


def scan_collection_errors(
    backend_root: str | Path,
    allowed_files: Iterable[str] | None = None,
    timeout: float = COLLECT_TIMEOUT,
) -> list[dict[str, Any]]:
    """跑 pytest --collect-only 捕获真实导入/收集错误（只读，不改测试）。"""
    root = Path(backend_root)
    allowed = {str(f).replace("\\", "/") for f in (
        allowed_files if allowed_files is not None else _default_allowed_files()
    )}
    if not allowed or not (root / "tests").is_dir():
        return []
    cmd = _pytest_python(root) + ["--collect-only", "-q", "tests/unit/auto_evolve"]
    try:
        proc = subprocess.run(
            cmd, cwd=str(root), capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace",
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.debug("pytest 收集扫描跳过(%s): %s", type(exc).__name__, exc)
        return []
    if proc.returncode == 0 and "ERROR" not in output:
        return []
    defects: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    import re
    pat = re.compile(r"(auto_evolve/engine/[A-Za-z0-9_]+\.py)")
    lines = output.splitlines()
    for idx, line in enumerate(lines):
        if not any(k in line for k in ("ERROR collecting", "ImportError", "ModuleNotFoundError", "SyntaxError")):
            continue
        ctx = "\n".join(lines[max(0, idx - 2): idx + 3])
        for rel in set(pat.findall(ctx)):
            rel = rel.replace("\\", "/")
            if rel not in allowed:
                continue
            key = (rel, line.strip()[:120])
            if key in seen:
                continue
            seen.add(key)
            defects.append(_make_defect(
                kind="import_error", file=rel, line=0,
                detail=f"pytest 收集/导入失败: {line.strip()[:220]}",
                severity=0.9, verifier=f"pytest_collect:{rel}",
            ))
    return defects[:4]


def scan_meta_gaps(
    data_dir: str | Path,
    allowed_files: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """把二阶自审的未解决元发现转成指向真实 .py 的代码缺陷观测。"""
    ddir = Path(data_dir)
    latest = ddir / "meta_findings_latest.json"
    if not latest.is_file():
        return []
    try:
        raw = json.loads(latest.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取元发现失败: %s", exc)
        return []
    rows = raw.get("findings") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        return []
    allowed = {str(f).replace("\\", "/") for f in (
        allowed_files if allowed_files is not None else _default_allowed_files()
    )}
    defects: list[dict[str, Any]] = []
    for item in rows[:30]:
        if not isinstance(item, dict):
            continue
        rule = str(item.get("rule_id") or "")
        title = str(item.get("title") or "")
        targets = item.get("targets") or []
        for t in targets:
            rel = str(t).replace("\\", "/")
            # 元发现 targets 相对仓库根（backend/auto_evolve/...），
            # 而自改白名单相对 backend 根（auto_evolve/...）。
            if rel.startswith("backend/"):
                rel = rel[len("backend/"):]
            while rel.startswith("./"):
                rel = rel[2:]
            if rel not in allowed:
                continue
            defects.append(_make_defect(
                kind="meta_gap", file=rel, line=0,
                detail=f"[{rule}] {title}"[:350],
                severity=0.6 if item.get("severity") == "high" else 0.5,
                verifier=f"meta_finding:{rule}:{rel}",
                extra={"meta_rule": rule, "suggested_fix": str(item.get("suggested_fix") or "")[:300]},
            ))
            break
    return defects[:4]


def collect_code_defects(
    backend_root: str | Path,
    *,
    data_dir: str | Path | None = None,
    allowed_files: Iterable[str] | None = None,
    max_defects: int = DEFAULT_MAX_DEFECTS,
    include_collection: bool = True,
    round_num: int = 0,
) -> list[dict[str, Any]]:
    """汇总全部真实代码缺陷，按类型配额 + 轮次确定性轮换。

    为什么不按严重度直接截断：实测源码里 `silent_except` 有上百处，
    直接降序取前 12 会把语法/导入/元发现等硬缺陷全挤掉，每轮又变成
    单一重复输入（重演模拟观测停滞）。因此先按 kind 分桶、轮内轮转取样。
    """
    root = Path(backend_root)
    files = list(allowed_files) if allowed_files is not None else _default_allowed_files()
    if not files:
        return []
    allowed = set(files)
    rows = scan_source_defects(root, allowed)
    if include_collection:
        rows.extend(scan_collection_errors(root, allowed))
    if data_dir is not None:
        rows.extend(scan_meta_gaps(Path(data_dir), allowed))
    seen: set[str] = set()
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in sorted(rows, key=lambda r: (-float(r["severity"]), r["file"], r["line"], r["detail"])):
        key = f"{row['file']}|{row['kind']}"
        if key in seen:
            continue
        seen.add(key)
        buckets.setdefault(str(row["kind"]), []).append(row)
    # 硬缺陷优先，其次按每类各 1 条做轮询直到填满预算
    priority = (
        "syntax_error", "import_error", "bare_except",
        "empty_stub", "meta_gap", "silent_except",
    )
    ordered_kinds = [k for k in priority if k in buckets] + [
        k for k in sorted(buckets) if k not in priority
    ]
    # 每类内部按轮次做确定性起点轮换，避免长期钉死同名文件
    rotated = {
        k: (v[abs(int(round_num)) % len(v):] + v[:abs(int(round_num)) % len(v)])
        if v else []
        for k, v in buckets.items()
    }
    out: list[dict[str, Any]] = []
    limit = max(10, int(max_defects))
    depth = 0
    while len(out) < limit:
        added = False
        for kind in ordered_kinds:
            items = rotated[kind]
            if depth < len(items):
                out.append(items[depth])
                added = True
                if len(out) >= limit:
                    break
        if not added:
            break
        depth += 1
    return out


def signature_drift(
    original_text: str,
    edited_text: str,
) -> Optional[str]:
    """比较编辑前后全部函数签名，返回首个漂移描述；无漂移返回 None。

    2027-01-02 真实案例（round 897 探针）：候选把
    `_rule_simulate(self, hypothesis: str, context: Dict, ...)` 改成
    `(self, hypothesis: dict, thought_experiment: dict, ...)`，
    13 道机器门与受影响单测全部放行，但调用方仍传 str → 运行时
    必然 AttributeError，且返回键从 prediction 换成 actual_outcome，
    每次规则模拟都静默降级为 passed=False——典型的奖励黑客
    （修掉 AST 气味、破坏原有行为）。候选提示词已承诺
    「保留公开签名与既有分支」，本函数把该承诺变成可机检验收项：
    既有函数的参数名/注解/返回注解任一变化即判漂移；新增函数不算。
    原文无法解析时返回 None（交由机器门与 fitness 把关）。
    """
    import ast as _ast

    def _sigs(text: str) -> Optional[dict[str, str]]:
        try:
            tree = _ast.parse(text)
        except SyntaxError:
            return None
        out: dict[str, str] = {}
        for node in _ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                try:
                    args = _ast.unparse(node.args)
                    ret = _ast.unparse(node.returns) if node.returns else ""
                    out[node.name] = f"{args}->{ret}"
                except Exception:  # noqa: BLE001
                    out[node.name] = "?"
        return out

    before = _sigs(original_text or "")
    after = _sigs(edited_text or "")
    if before is None or after is None:
        return None
    for name in sorted(set(before) & set(after)):
        if before[name] != after[name]:
            return f"{name}: {before[name]} -> {after[name]}"
    # 既有函数被整体删除同样视为漂移（调用方可能仍引用）
    removed = sorted(set(before) - set(after))
    if removed:
        return f"removed_functions: {', '.join(removed[:5])}"
    return None


def verify_defect(
    backend_root: str | Path,
    defect: dict[str, Any],
) -> tuple[bool, str]:
    """确定性复验缺陷是否仍然存在。

    Returns:
        (still_present, reason)。still_present=False 表示缺陷已被修复，
        可作为 DGM 候选的机器奖励信号（RLVR）。
    """
    root = Path(backend_root)
    rel = str((defect or {}).get("file") or "").replace("\\", "/")
    kind = str((defect or {}).get("kind") or "")
    line = int((defect or {}).get("line") or 0)
    path = root / rel
    if not rel or not path.is_file():
        return False, "file_removed"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return True, f"read_error:{exc}"
    verifier = str((defect or {}).get("verifier") or "")
    if kind == "syntax_error" or verifier.startswith("py_compile:"):
        try:
            compile(text, rel, "exec")
            return False, "compiles_clean"
        except SyntaxError as exc:
            return True, f"syntax_error:{exc.msg}"
        except Exception as exc:  # noqa: BLE001
            return True, f"compile_error:{type(exc).__name__}"
    if verifier.startswith("ast:"):
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError as exc:
            return True, f"syntax_error:{exc.msg}"
        rule = verifier.split(":")[1] if len(verifier.split(":")) > 1 else kind
        if rule == "bare_except":
            hit = any(
                isinstance(n, ast.ExceptHandler) and n.type is None
                and _handler_covers_line(n, line)
                for n in ast.walk(tree)
            )
            return (hit, "bare_except_present" if hit else "bare_except_fixed")
        if rule == "silent_except":
            hit = any(
                isinstance(n, ast.ExceptHandler) and _is_stub_body(n.body)
                and _handler_covers_line(n, line)
                for n in ast.walk(tree)
            )
            return (hit, "silent_except_present" if hit else "silent_except_fixed")
        if rule == "empty_stub":
            name = verifier.split(":")[-1] if len(verifier.split(":")) > 3 else ""
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                    if not _is_stub_body(node.body):
                        return False, "stub_implemented"
                    return True, "stub_still_empty"
            return False, "stub_removed"
    if verifier.startswith("pytest_collect:"):
        rows = scan_collection_errors(root, [rel])
        same = [r for r in rows if r["file"] == rel]
        return (bool(same), "collection_error_present" if same else "collection_clean")
    if verifier.startswith("meta_finding:"):
        # 元发现是启发式缺口，代码只要通过编译且未引入语法退步即视为可继续；
        # 精确关闭由二阶自审下一轮重新判定，不能用同一规则自证通过。
        try:
            compile(text, rel, "exec")
            return False, "meta_gap_deferred_to_self_audit"
        except SyntaxError as exc:
            return True, f"syntax_error:{exc.msg}"
    # 未知 verifier：保守认为仍存在，不发放奖励
    return True, "unknown_verifier"


def is_simulated_failure(observation: dict[str, Any]) -> bool:
    """识别历史 --inject-simulated 注入的外部工具假故障（用于过滤遗留账本）。"""
    row = observation or {}
    tool = str(row.get("tool") or row.get("tool_name") or "")
    if tool not in _SIMULATED_TOOLS:
        return False
    err = str(row.get("error") or row.get("comment") or "")
    return any(mark in err for mark in (
        "ConnectionTimeout", "ConnectionRefused", "HTTPError 503",
        "JSONDecodeError: Expecting property name", "SMTPAuthenticationError",
    ))


# ════════════════════════════════════════════════════════════════
# 行为探针（调用点契约）：编辑前后真实调用被改函数，比对行为。
#
# 动机（round 897 真实标本）：签名漂移探针能拦「改签名」，但拦不住
# 「签名不动、语义退化」——候选把 except:pass 改成返回错误形状兜底，
# 静态复验器判"已修复"，运行时每次调用都静默降级。行为探针在子进程里
# 用签名合成参数实际调用缺陷行所在函数，比对返回键集/异常/类型。
# 原函数本来就异常时探针放行（可能正是修复机会）；任何一步失败都
# 返回 None（探针不可用不裁决，交给其余门禁）。
# ════════════════════════════════════════════════════════════════

_PROBE_SCRIPT = r'''
import asyncio, importlib, inspect, json, sys


def _synth(ann):
    a = getattr(ann, "__name__", None) or str(ann or "")
    a = a.lower()
    if "str" in a:
        return "probe"
    if "int" in a or "float" in a:
        return 1
    if "bool" in a:
        return True
    if "dict" in a or "mapping" in a:
        return {}
    if "list" in a or "sequence" in a or "tuple" in a or "set" in a:
        return []
    return None


def main():
    modname, cls, fname = sys.argv[1], (sys.argv[2] or None), sys.argv[3]
    try:
        mod = importlib.import_module(modname)
    except Exception as exc:
        print(json.dumps({"status": "import_error", "exc": type(exc).__name__}))
        return
    target = None
    if cls:
        klass = getattr(mod, cls, None)
        inst = None
        if klass is not None:
            for args in ((), (None,)):
                try:
                    inst = klass(*args)
                    break
                except Exception:
                    continue
        if inst is not None:
            target = getattr(inst, fname, None)
    else:
        target = getattr(mod, fname, None)
    if target is None:
        print(json.dumps({"status": "missing"}))
        return
    pos, kw = [], {}
    try:
        for name, p in inspect.signature(target).parameters.items():
            if p.kind in (inspect.Parameter.VAR_POSITIONAL,
                          inspect.Parameter.VAR_KEYWORD):
                continue
            v = p.default if p.default is not inspect.Parameter.empty \
                else _synth(p.annotation)
            if p.kind == inspect.Parameter.KEYWORD_ONLY:
                kw[name] = v
            else:
                pos.append(v)
    except (TypeError, ValueError):
        print(json.dumps({"status": "no_signature"}))
        return
    try:
        if inspect.iscoroutinefunction(target):
            out = asyncio.run(target(*pos, **kw))
        else:
            out = target(*pos, **kw)
    except Exception as exc:
        print(json.dumps({"status": "exc", "exc": type(exc).__name__}))
        return
    keys = sorted(out.keys()) if isinstance(out, dict) else None
    print(json.dumps({"status": "ok", "type": type(out).__name__,
                      "keys": keys, "repr": repr(out)[:160]}))


main()
'''


def enclosing_function(file_text: str, line: int) -> Optional[tuple[Optional[str], str]]:
    """返回覆盖 line 的函数 (所属类名或 None, 函数名)；找不到返回 None。"""
    if not file_text or line <= 0:
        return None
    try:
        tree = ast.parse(file_text)
    except SyntaxError:
        return None
    hit: Optional[tuple[Optional[str], str]] = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        start = int(getattr(node, "lineno", 0))
        end = int(getattr(node, "end_lineno", start) or start)
        if start <= line <= end:
            cls = None
            for parent in ast.walk(tree):
                if isinstance(parent, ast.ClassDef):
                    for item in parent.body:
                        if item is node:
                            cls = parent.name
                            break
                    if cls:
                        break
            hit = (cls, node.name)
            break
    return hit


def extract_code_window(
    file_text: str,
    line: int,
    max_lines: int = 30,
) -> Optional[tuple[int, int, str]]:
    """提取覆盖缺陷行的最小编辑窗口（DGM 小补丁通道的精准上下文）。

    返回 (start_line, end_line, window_text)：1-based 闭区间。
    优先取覆盖缺陷行的最小完整函数体；函数体超过 max_lines 时以缺陷行
    为中心截取 max_lines 行（替换器靠 py_compile + signature_drift 兜底）。
    无法解析 AST 时回退 ±10 行。彻底不可用返回 None。
    """
    text = file_text or ""
    ln = int(line or 0)
    if not text or ln <= 0:
        return None
    lines = text.splitlines()
    if not lines:
        return None

    def _slice(s: int, e: int) -> tuple[int, int, str]:
        s = max(1, min(s, len(lines)))
        e = max(s, min(e, len(lines)))
        return s, e, "\n".join(lines[s - 1:e])

    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _slice(ln - 10, ln + 10)
    best: Optional[tuple[int, int]] = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        s = int(getattr(node, "lineno", 0))
        e = int(getattr(node, "end_lineno", s) or s)
        if s <= ln <= e and (best is None or (e - s) < (best[1] - best[0])):
            best = (s, e)
    if best is None:
        return _slice(ln - 10, ln + 10)
    start, end = best
    if end - start + 1 <= max(max_lines, 5):
        return _slice(start, end)
    half = max(max_lines, 5) // 2
    s2 = max(start, min(ln - half, end - max_lines + 1))
    e2 = min(end, s2 + max_lines - 1)
    return _slice(s2, e2)


def run_behavior_probe(
    backend_root: str | Path,
    file_rel: str,
    line: int,
    timeout: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """在子进程里实际调用缺陷行所在函数，返回行为快照；失败返回 None。

    快照字段：status(ok/exc/missing/import_error/no_signature)、
    type(返回类型名)、keys(返回 dict 的键集)、exc(异常类名)。
    """
    import os as _os
    import subprocess as _sp
    import sys as _sys

    root = Path(backend_root)
    rel = str(file_rel or "").replace("\\", "/")
    try:
        text = (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    loc = enclosing_function(text, int(line or 0))
    if not loc:
        return None
    cls, fname = loc
    modname = rel[:-3].replace("/", ".") if rel.endswith(".py") else rel.replace("/", ".")
    venv_py = root / ".venv" / "Scripts" / "python.exe"
    py = str(venv_py) if venv_py.is_file() else _sys.executable
    if timeout is None:
        try:
            timeout = float(_os.environ.get("YZT_DGM_PROBE_TIMEOUT", "30"))
        except (TypeError, ValueError):
            timeout = 30.0
    try:
        proc = _sp.run(
            [py, "-c", _PROBE_SCRIPT, modname, cls or "", fname],
            cwd=str(root), capture_output=True, text=True,
            timeout=timeout, encoding="utf-8", errors="replace",
        )
    except (_sp.TimeoutExpired, OSError, ValueError):
        return None
    for ln in reversed((proc.stdout or "").strip().splitlines()):
        ln = ln.strip()
        if ln.startswith("{"):
            try:
                row = json.loads(ln)
            except ValueError:
                continue
            return row if isinstance(row, dict) else None
    return None


def compare_probes(
    before: Optional[dict[str, Any]],
    after: Optional[dict[str, Any]],
) -> tuple[bool, str]:
    """比对编辑前后的行为快照。返回 (行为是否稳定, 原因)。

    判定规则（宁可漏判、不可误杀）：
    - 任一侧探针不可用 → 放行（交给其余门禁）；
    - 原函数本来就抛异常 → 放行（这正是修复机会）；
    - 原本 ok、编辑后抛新异常 → 判失败；
    - 返回 dict 键集或返回类型名变化 → 判失败（897 标本即此形态）。
    """
    if not before or not after:
        return True, "probe_unavailable"
    for s in (before.get("status"), after.get("status")):
        if s in ("missing", "import_error", "no_signature", "skipped"):
            return True, "probe_skipped"
    if before.get("status") == "exc":
        return True, "baseline_exception"
    if after.get("status") == "exc":
        return False, f"new_exception:{after.get('exc')}"
    if before.get("keys") is not None and after.get("keys") is not None \
            and before["keys"] != after["keys"]:
        return False, f"keys_changed:{before['keys']}->{after['keys']}"
    if before.get("type") != after.get("type"):
        return False, f"return_type_changed:{before.get('type')}->{after.get('type')}"
    return True, "behavior_stable"
