# -*- coding: utf-8 -*-
"""门3.11 契约漂移守卫 — 拦住「import 通过但调用必炸」的自改。

事故原型（三次同型，均通过全部旧验证门落地）：
- 6f21cc51 (11-14) json_parser._layer1_strict_parse 拆成单参 → 调用方传 4 参
  → LLM 反思 656 轮 100% TypeError → 引擎哑火 19 天
- be28c35b (12-03) credential_manager._check_cache 拆成单参 → get_credential 传 2 参
  → 凭据获取链路必炸
- 01d573a1 (12-03) retry_policy.classify_error 死代码 → 同名方法在别的模块里
  被误认成消费者（门3.10 正则跨文件按方法名匹配，无导入关系约束）

设计原则：
1. **差分感知**：只检查本次 diff 中签名变化或被删除的符号。存量问题不卡门，
   否则高频自改文件会因为历史欠账永远无法进化。
2. **同文件硬拦**：被改符号的调用方在同一文件内（self.method / func()）时，
   签名不兼容是可判定的 TypeError，必须拦。三次事故全部属于这一类。
3. **跨文件只告警**：跨文件同名方法可能是完全无关的类（见 classify_error），
   无类型信息时硬拦会误报 → 只记入 issues 供 mentor/日志观察。
4. **设施故障放行**：AST 解析失败等守卫自身问题不回滚进化（避免另一种假拦截），
   但返回 ok=True 时 reason 里必须写明跳过的理由，不许静默。
"""
from __future__ import annotations

import ast
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Signature:
    """一个函数/方法的可调用契约（只关心 arity 与关键字契约）。"""

    name: str
    cls: str | None
    params: tuple[str, ...]
    min_pos: int
    max_pos: int | None
    kwonly: tuple[str, ...]
    kwonly_required: frozenset[str]
    vararg: bool
    kwarg: bool
    line: int
    static: bool = False

    @property
    def key(self) -> str:
        return f"{self.cls}.{self.name}" if self.cls else self.name


@dataclass(frozen=True)
class CallSite:
    name: str
    cls_scope: str | None
    receiver: str  # none | self | cls | other
    n_pos: int
    keywords: frozenset[str]
    has_star: bool
    line: int
    receiver_name: str = ""  # obj.method(...) 里的 obj；Class.method(...) 里的类名


def _signature(node: ast.AST, cls: str | None) -> Signature | None:
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return None
    a = node.args
    positional = list(a.posonlyargs) + list(a.args)
    names = tuple(x.arg for x in positional)
    n = len(names)
    n_defaults = len(a.defaults)
    kwonly = tuple(x.arg for x in a.kwonlyargs)
    required = frozenset(
        name for name, default in zip(kwonly, a.kw_defaults) if default is None
    )
    is_static = any(
        isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list
    )
    return Signature(
        name=node.name,
        cls=cls,
        params=names,
        min_pos=n - n_defaults,
        max_pos=None if a.vararg else n,
        kwonly=kwonly,
        kwonly_required=required,
        vararg=a.vararg is not None,
        kwarg=a.kwarg is not None,
        line=getattr(node, "lineno", 0),
        static=is_static,
    )


def _collect_signatures(tree: ast.Module) -> dict[str, Signature]:
    out: dict[str, Signature] = {}
    for node in tree.body:
        sig = _signature(node, None)
        if sig:
            out[sig.key] = sig
        if isinstance(node, ast.ClassDef):
            for sub in node.body:
                sub_sig = _signature(sub, node.name)
                if sub_sig:
                    out[sub_sig.key] = sub_sig
    return out


def _receiver_of(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return "none"
    if isinstance(func, ast.Attribute):
        value = func.value
        if isinstance(value, ast.Name) and value.id in ("self", "cls"):
            return value.id
        return "other"
    return "unknown"


def _receiver_name(func: ast.AST) -> str:
    """取 receiver 的源码名字，用于识别 Class.method(...) 这种显式类调用。"""
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return func.value.id
    return ""


def _collect_calls(tree: ast.Module) -> list[CallSite]:
    calls: list[CallSite] = []

    class _Walker(ast.NodeVisitor):
        def __init__(self) -> None:
            self.cls: str | None = None

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            old = self.cls
            self.cls = node.name
            for stmt in node.body:
                self.visit(stmt)
            self.cls = old

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.visit_FunctionDef(node)

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            nested = self.cls
            for deco in node.decorator_list:
                if isinstance(deco, ast.Name) and deco.id == "staticmethod":
                    nested = None
                    break
            old = self.cls
            self.cls = nested
            for stmt in node.body:
                self.visit(stmt)
            self.cls = old

        def visit_Call(self, node: ast.Call) -> None:
            func = node.func
            name = None
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name:
                has_star = any(isinstance(a, ast.Starred) for a in node.args) or any(
                    k.arg is None for k in node.keywords
                )
                calls.append(CallSite(
                    name=name,
                    cls_scope=self.cls,
                    receiver=_receiver_of(func),
                    n_pos=len(node.args),
                    keywords=frozenset(k.arg for k in node.keywords if k.arg),
                    has_star=has_star,
                    line=getattr(node, "lineno", 0),
                    receiver_name=_receiver_name(func),
                ))
            self.generic_visit(node)

    _Walker().visit(tree)
    return calls


def _accepts(sig: Signature, call: CallSite) -> tuple[bool, str]:
    """判断某个调用点在新签名下是否仍可调用。bound method 要补回 self。"""
    if call.has_star:
        return True, "动态调用，静态不可判定"
    # Class.method(x) 是未绑定调用，不会自动补 self；obj.method(x) 才补。
    # 12-04 假绿事故正是类名调用实例方法：补了 self 反而误判为兼容。
    explicit_class_call = (
        call.receiver == "other" and call.receiver_name == sig.cls
    )
    bound = (
        sig.cls is not None and not sig.static
        and call.receiver != "none" and not explicit_class_call
    )
    n = call.n_pos + (1 if bound else 0)
    if n < sig.min_pos:
        return False, f" positional {n} < 最少 {sig.min_pos}"
    if sig.max_pos is not None and n > sig.max_pos:
        return False, f" positional {n} > 最多 {sig.max_pos}"
    known = set(sig.params) | set(sig.kwonly)
    for kw in sorted(call.keywords):
        if kw not in known and not sig.kwarg:
            return False, f" 未知关键字参数 {kw!r}"
    missing = sig.kwonly_required - call.keywords
    if missing:
        return False, f" 缺少必传关键字参数 {sorted(missing)}"
    return True, ""


def _changed_signatures(
    old: dict[str, Signature], new: dict[str, Signature]
) -> tuple[list[Signature], list[Signature]]:
    changed: list[Signature] = []
    removed: list[Signature] = []
    for key, before in old.items():
        after = new.get(key)
        if after is None:
            removed.append(before)
        elif (
            before.min_pos != after.min_pos
            or before.max_pos != after.max_pos
            or before.kwonly != after.kwonly
            or before.kwonly_required != after.kwonly_required
            or before.kwarg != after.kwarg
            or before.vararg != after.vararg
        ):
            changed.append(after)
    return changed, removed


def _same_file_issues(
    targets: list[Signature], calls: list[CallSite]
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for sig in targets:
        for call in calls:
            if call.name != sig.name:
                continue
            if sig.cls:
                # 同作用域调用，或 Class.method(...) 显式类调用；跨类同名跳过防误判
                if call.cls_scope != sig.cls and call.receiver_name != sig.cls:
                    continue
                if not sig.static and call.receiver == "none":
                    continue
            else:
                if call.receiver != "none":
                    continue
            ok, why = _accepts(sig, call)
            if not ok:
                issues.append({
                    "severity": "BLOCK",
                    "symbol": sig.key,
                    "line": call.line,
                    "detail": f"调用点 {call.name}(...){why}",
                })
    return issues


def _cross_file_warnings(
    targets: list[Signature], project_root: Path, self_path: Path,
    max_files: int = 400,
) -> list[dict[str, Any]]:
    """跨文件同名调用只告警——无类型信息，硬拦会误伤无关类。"""
    names = {s.name for s in targets}
    if not names:
        return []
    warnings: list[dict[str, Any]] = []
    scanned = 0
    for path in project_root.rglob("*.py"):
        if scanned >= max_files:
            break
        if path == self_path:
            continue
        sp = sp_norm = str(path).replace("\\", "/")
        if any(x in sp_norm for x in ("/.trash/", "/genomes/", "/__pycache__/", "/tests/", "/node_modules/")):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        if not any(n in text for n in names):
            continue
        scanned += 1
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for call in _collect_calls(tree):
            if call.name not in names:
                continue
            for sig in targets:
                if sig.name != call.name or sig.cls is None:
                    continue
                if (not sig.static and call.cls_scope
                        and call.cls_scope != sig.cls
                        and call.receiver_name != sig.cls):
                    continue
                ok, why = _accepts(sig, call)
                if not ok:
                    warnings.append({
                        "severity": "WARN",
                        "symbol": sig.key,
                        "file": sp,
                        "line": call.line,
                        "detail": f"跨文件同名调用疑似不兼容{why}（未硬拦，需人工/mentor 确认）",
                    })
    return warnings[:40]


def _added_call_issues(
    old_calls: list[CallSite], new_calls: list[CallSite],
    sigs: dict[str, Signature],
) -> list[dict[str, Any]]:
    """检查本次新增的调用形态是否适配当前定义（定义没改但调用改坏的情形）。

    用 multiset 差分而非行号匹配：重构时行号会漂移，但「出现了一种此前
    没有的调用形态」这件事是稳定的。存量不兼容调用不重复报（差分感知）。
    """
    from collections import Counter

    def shape(c: CallSite):
        return (c.name, c.cls_scope, c.receiver, c.receiver_name, c.n_pos, c.keywords)

    added = Counter(shape(c) for c in new_calls) - Counter(shape(c) for c in old_calls)
    issues: list[dict[str, Any]] = []
    for name, cls_scope, receiver, receiver_name, n_pos, keywords in added.elements():
        candidates = []
        for sig in sigs.values():
            if sig.name != name:
                continue
            if sig.cls:
                if not sig.static and cls_scope != sig.cls and receiver_name != sig.cls:
                    continue
                if not sig.static and receiver == "none":
                    continue
            elif receiver != "none":
                continue
            candidates.append(sig)
        if not candidates:
            continue  # 外部符号，本文件无定义，不判
        probe = CallSite(
            name, cls_scope, receiver, n_pos, keywords, False, 0, receiver_name
        )
        results = [_accepts(sig, probe) for sig in candidates]
        if any(ok for ok, _ in results):
            continue
        first = candidates[0]
        issues.append({
            "severity": "BLOCK",
            "symbol": first.key,
            "line": 0,
            "detail": f"新增调用形态 {name}({n_pos} positional){results[0][1]}",
        })
    return issues


def check_signature_contract(
    file_path: str,
    new_code: str,
    old_code: str | None = None,
    project_root: str | None = None,
    cross_file: bool = True,
) -> dict[str, Any]:
    """检查本次修改是否造成调用契约漂移。

    Args:
        file_path: 被修改文件（相对项目根或绝对路径）
        new_code: 待落盘的新代码
        old_code: 磁盘旧代码；None 时自动从 file_path 读取
        project_root: 项目根目录，用于跨文件告警扫描
        cross_file: 是否做跨文件告警扫描（默认开，可关以提升速度）

    Returns:
        {"ok": bool, "reason": str, "issues": [...]}。
        ok=False 只由同文件确定不兼容的 BLOCK 触发。
    """
    root = Path(project_root) if project_root else Path.cwd()
    target = Path(file_path)
    if not target.is_absolute():
        target = root / target
    try:
        if old_code is None:
            old_code = target.read_text(encoding="utf-8")
    except Exception as exc:
        return {"ok": True, "reason": f"读不到旧代码，守卫跳过: {type(exc).__name__}",
                "issues": []}
    try:
        old_tree = ast.parse(old_code)
        new_tree = ast.parse(new_code)
    except SyntaxError as exc:
        # 语法门会单独拦，这里不重复也不假拦
        return {"ok": True, "reason": f"AST 解析失败，守卫跳过（语法门负责）: {exc}",
                "issues": []}

    old_sigs = _collect_signatures(old_tree)
    new_sigs = _collect_signatures(new_tree)
    changed, removed = _changed_signatures(old_sigs, new_sigs)
    added_issues = _added_call_issues(
        _collect_calls(old_tree), _collect_calls(new_tree), new_sigs
    )
    if not changed and not removed:
        if added_issues:
            return {
                "ok": False,
                "reason": "新增调用形态不兼容: "
                          + "; ".join(i["detail"] for i in added_issues[:3]),
                "issues": added_issues,
            }
        return {"ok": True, "reason": "无签名变化与新增调用形态", "issues": []}

    calls = _collect_calls(new_tree)
    # 删除符号：同文件若还有同名调用，极可能炸（除非有意改调用方为别的符号）
    removed_like = [
        Signature(s.name, s.cls, (), s.min_pos, s.max_pos, (), s.kwonly_required,
                  s.vararg, s.kwarg, s.line)
        for s in removed
    ]
    issues = _same_file_issues(changed + removed_like, calls) + added_issues
    warns = _cross_file_warnings(changed + removed_like, root, target) if cross_file else []
    all_issues = issues + warns
    if issues:
        detail = "; ".join(
            f"{i['symbol']}@{i['line']}: {i['detail']}" for i in issues[:4]
        )
        return {"ok": False, "reason": f"同文件调用契约不兼容: {detail}",
                "issues": all_issues}
    reason = (
        f"签名变更 {len(changed)} 个 / 删除 {len(removed)} 个，同文件调用点全部兼容"
        + (f"，跨文件疑似 {len(warns)} 处（仅告警）" if warns else "")
    )
    return {"ok": True, "reason": reason, "issues": all_issues}
