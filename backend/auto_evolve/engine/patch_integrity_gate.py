# -*- coding: utf-8 -*-
"""补丁完整性门 —— 把「提案声称的能力」与「diff 实际语义」对齐。

背景（2026-12-09 生产事故）：
  系统自进化产出的 5 笔 applied 提交中，4 笔是假改进：
  - f21f9562：把真实凭证预检掏空成恒 True，并删掉告警计数（能力倒退）
  - 056417c2：把 dynamic_reload_module 的 (bool, str) 改成 bool，
    而生产调用点仍按二元组解包 → 必崩
  - ef3a176e / 9b081711：只做等价控制流改写，却声称"重试 / 预检 / 缓存"

旧门只查复杂度 / diff 行数 / 死代码，查不出"挂羊头卖狗肉"。
本门用**可执行判据**（AST + 真实生产调用点）而非 LLM 裁判：
论文《Auditing Reward Hackability in Code RL Training Environments》(2026)
实测 LLM judge 在 38% 可核验判断上出错，结论是"能用执行决定的就用执行决定"。

四道规则：
  M-HOLLOWING       旧函数基于状态判定、新函数退化为常量返回且丢失状态读取
  M-SIGNATURE-BREAK 返回/参数形状变窄，且仓库真实生产调用点仍按旧形状使用
  M-CLAIM-UNFULFILLED 声称的能力词在 diff 新增行里找不到对应实现标记
  M-DEAD-FIELD      新增 dataclass 字段 / 局部变量无任何真实消费者
                    （to_dict 等序列化透传不算；按类名匹配同类实例，
                     避免把别的类的同名字段误当消费者）
"""
from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

__all__ = ["PatchIntegrityGate", "PatchIntegrityResult"]


@dataclass
class PatchIntegrityResult:
    passed: bool
    rule_id: str = ""
    reason: str = ""
    details: dict = field(default_factory=dict)


@dataclass(frozen=True)
class _Capability:
    name: str
    claim: re.Pattern
    marker: re.Pattern


# 声称的能力 → 新增行必须出现的可执行标记。
# 泛化词（修复/改进/优化/增强）不在此列——它们本身不承诺具体能力。
_CAPABILITIES: tuple[_Capability, ...] = (
    _Capability("retry", re.compile(r"retry|retries|backoff|重试|退避", re.I),
                re.compile(r"retry|retries|backoff|attempt|重试|退避|max_retries", re.I)),
    _Capability("cache", re.compile(r"cache|缓存", re.I),
                re.compile(r"cache|cached|memo|ttl|expire|缓存|命中", re.I)),
    _Capability("preflight", re.compile(r"preflight|预检|预检查|校验", re.I),
                re.compile(r"preflight|precheck|validate|verify|check|预检|校验|验证", re.I)),
    _Capability("fallback", re.compile(r"fallback|回退|降级|兜底", re.I),
                re.compile(r"fallback|except|default|回退|降级|兜底", re.I)),
    _Capability("alert", re.compile(r"alert|告警|报警|通知", re.I),
                re.compile(r"alert|warning|notify|告警|报警|通知", re.I)),
    _Capability("diagnostic", re.compile(r"diagnos|错误定位|定位|诊断|结构化错误", re.I),
                re.compile(r"diagnos|lineno|colno|location|error|定位|诊断", re.I)),
    _Capability("timeout", re.compile(r"timeout|超时|限流|速率限制", re.I),
                re.compile(r"timeout|deadline|rate.limit|cooldown|超时|限流|冷却", re.I)),
    _Capability("auth", re.compile(r"auth|认证|鉴权", re.I),
                re.compile(r"auth|credential|token|password|secret|认证|鉴权|凭证", re.I)),
    _Capability("observability", re.compile(r"observab|可观测|日志", re.I),
                re.compile(r"logger|logging|log_|日志|metric|trace", re.I)),
)

_SCAN_EXCLUDED = frozenset({
    ".git", ".trash", "__pycache__", "node_modules", "venv", ".venv",
    "data", "genomes", "tests", "unit_tests", "e2e", "dist", "build",
})


class PatchIntegrityGate:
    """采纳前置门：拒绝空洞化、签名破坏与声称未落地的补丁。"""

    def check(
        self,
        file_path: str,
        old_code: str,
        new_code: str,
        description: str = "",
        project_root: Optional[str] = None,
    ) -> PatchIntegrityResult:
        try:
            old_tree = ast.parse(old_code) if old_code.strip() else ast.Module(body=[], type_ignores=[])
            new_tree = ast.parse(new_code)
        except SyntaxError as exc:
            return PatchIntegrityResult(False, "M-PATCH-SYNTAX", f"补丁语法错误: {exc}")

        old_fns = self._functions(old_tree)
        new_fns = self._functions(new_tree)
        changed = [n for n, fn in new_fns.items() if n in old_fns and ast.dump(fn) != ast.dump(old_fns[n])]

        # 1) 空洞化：基于状态判定 → 常量返回，且丢失真实状态读取
        hollow = [n for n in changed if self._is_hollowed(old_fns[n], new_fns[n])]
        if hollow:
            return PatchIntegrityResult(
                False, "M-HOLLOWING",
                f"函数 {', '.join(hollow[:3])} 被掏空为常量返回，丢失原有状态判定/副作用",
                {"functions": hollow},
            )

        # 2) 签名/返回形状变窄 + 真实生产调用点仍按旧形状使用
        broken = self._signature_breaks(project_root or ".", old_fns, new_fns, changed)
        if broken:
            return PatchIntegrityResult(
                False, "M-SIGNATURE-BREAK",
                f"签名变窄但生产调用点未同步: {', '.join(broken[:3])}",
                {"functions": broken},
            )

        # 3) 声称落地：能力词必须在新增行中找到对应实现
        if description.strip():
            added = self._added_lines(old_code, new_code)
            gaps = self._claim_gaps(description, added)
            if gaps:
                return PatchIntegrityResult(
                    False, "M-CLAIM-UNFULFILLED",
                    f"提案声称的能力未在新增代码中落地: {', '.join(gaps)}",
                    {"gaps": gaps, "added_lines": len(added)},
                )

        # 4) 新增字段/变量必须有真实消费者（2026-12-11 生产事故：
        #    skill_atoms 韧性字段只定义在 dataclass + to_dict，orchestrator
        #    的 _blocker_meta 赋值后从未读取）。序列化方法内的读取不算消费者。
        dead = _dead_field_names(
            new_tree, old_code, new_code, project_root or ".", file_path,
        )
        if dead:
            return PatchIntegrityResult(
                False, "M-DEAD-FIELD",
                f"新增字段/变量无任何生产消费者: {', '.join(dead[:5])}",
                {"dead_fields": dead},
            )

        return PatchIntegrityResult(True, reason="补丁完整性通过", details={"changed": changed})

    # ── AST 工具 ─────────────────────────────────────────────
    @staticmethod
    def _functions(tree: ast.Module) -> dict[str, ast.FunctionDef]:
        out: dict[str, ast.FunctionDef] = {}

        def walk(node: ast.AST, prefix: str = "") -> None:
            for child in getattr(node, "body", []):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[prefix + child.name] = child
                elif isinstance(child, ast.ClassDef):
                    walk(child, f"{prefix}{child.name}.")

        walk(tree)
        return out

    @staticmethod
    def _returns(fn: ast.AST) -> list[ast.expr]:
        return [n.value for n in ast.walk(fn) if isinstance(n, ast.Return) and n.value is not None]

    @staticmethod
    def _attrs(fn: ast.AST) -> set[str]:
        return {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}

    @classmethod
    def _is_hollowed(cls, old_fn: ast.AST, new_fn: ast.AST) -> bool:
        old_returns = cls._returns(old_fn)
        new_returns = cls._returns(new_fn)
        if not old_returns or not new_returns:
            return False
        # 旧函数有状态相关返回，新函数全部退化为常量
        if all(isinstance(r, ast.Constant) for r in new_returns) and any(
            not isinstance(r, ast.Constant) for r in old_returns
        ):
            lost = cls._attrs(old_fn) - cls._attrs(new_fn)
            return bool(lost)
        # 旧函数读实例状态，新函数完全不读且返回值简化为字面量
        if cls._attrs(old_fn) and not cls._attrs(new_fn) and all(
            isinstance(r, ast.Constant) for r in new_returns
        ):
            return True
        return False

    @staticmethod
    def _return_is_tuple(fn: ast.AST) -> bool:
        return any(isinstance(r, ast.Tuple) for r in PatchIntegrityGate._returns(fn))

    @classmethod
    def _signature_breaks(
        cls,
        project_root: str,
        old_fns: dict,
        new_fns: dict,
        changed: Iterable[str],
    ) -> list[str]:
        broken: list[str] = []
        for name in changed:
            old_fn, new_fn = old_fns[name], new_fns[name]
            short = name.rsplit(".", 1)[-1]
            tuple_narrowed = cls._return_is_tuple(old_fn) and not cls._return_is_tuple(new_fn)
            old_args = [a.arg for a in old_fn.args.args]
            new_args = [a.arg for a in new_fn.args.args]
            args_narrowed = bool(old_args) and not set(old_args).issubset(set(new_args))
            if not (tuple_narrowed or args_narrowed):
                continue
            if cls._has_multi_unpack_call(Path(project_root), short):
                broken.append(name)
        return broken

    @staticmethod
    def _has_multi_unpack_call(root: Path, func_name: str) -> bool:
        """扫描真实生产调用点（排除测试/归档/生成物）是否存在多元解包。"""
        roots = [root / "auto_evolve" / "engine", root]
        seen: set[Path] = set()
        for base in roots:
            if not base.exists():
                continue
            paths = base.rglob("*.py") if base != root else base.glob("*.py")
            for path in paths:
                if path in seen or not path.is_file():
                    continue
                seen.add(path)
                if any(part in _SCAN_EXCLUDED for part in path.parts):
                    continue
                try:
                    tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
                except (SyntaxError, OSError):
                    continue
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
                        continue
                    call = node.value.func
                    called = call.attr if isinstance(call, ast.Attribute) else (
                        call.id if isinstance(call, ast.Name) else ""
                    )
                    if called != func_name:
                        continue
                    for target in node.targets:
                        if isinstance(target, (ast.Tuple, ast.List)) and len(target.elts) >= 2:
                            return True
        return False

    @staticmethod
    def _added_lines(old_code: str, new_code: str) -> str:
        diff = difflib.unified_diff(
            old_code.splitlines(), new_code.splitlines(), n=0, lineterm="",
        )
        return "\n".join(
            line[1:] for line in diff
            if line.startswith("+") and not line.startswith("+++")
        )

    # 提案描述里常夹带「候选要求 / 评审建议 / 受限制暂不可改」等上下文，
    # 或弱点 remedy 里的反向指令（暂停/不要/避免）与范围外动作（收集样本/建回归集），
    # 这些不是本轮承诺，不能拿来判未落地（否则良性小改进会被误拦）。
    _CONTEXT_CLAUSE = re.compile(
        r"候选要求|评审建议|暂不可|受.{0,20}限制|故本轮|避免重复|而不做|而不是|不强制"
        r"|暂停|停止|禁止|不要|避免|收集失败|建立回归集|泛化重复进化"
    )

    @classmethod
    def _actionable_description(cls, description: str) -> str:
        clauses = re.split(r"[；;。\n]", description)
        return "；".join(c for c in clauses if not cls._CONTEXT_CLAUSE.search(c))

    @classmethod
    def _claim_gaps(cls, description: str, added: str) -> list[str]:
        actionable = cls._actionable_description(description)
        gaps: list[str] = []
        for cap in _CAPABILITIES:
            if cap.claim.search(actionable) and not cap.marker.search(added):
                gaps.append(cap.name)
        return gaps


# ── M-DEAD-FIELD: 新增字段/变量必须有真实消费者 ────────────────
_SERIALIZERS = frozenset({
    "to_dict", "asdict", "model_dump", "dict", "serialize", "to_json", "to_jsonable",
})


def _iter_production_py(root: Path):
    """生产代码文件流：排除测试 / 归档 / 基因组快照。"""
    seen: set[Path] = set()
    for base in (root / "auto_evolve" / "engine", root):
        if not base.exists():
            continue
        paths = base.rglob("*.py") if base != root else base.glob("*.py")
        for path in paths:
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            if any(part in _SCAN_EXCLUDED for part in path.parts):
                continue
            yield path


def _added_line_numbers(old_code: str, new_code: str) -> set[int]:
    """从 unified_diff 的 hunk 头推进行号，得到新代码中新增行的行号。"""
    diff = difflib.unified_diff(
        old_code.splitlines(), new_code.splitlines(), n=0, lineterm="",
    )
    nums: set[int] = set()
    cur = 0
    for line in diff:
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)(?:[, ]|$)", line)
            cur = int(m.group(1)) if m else 0
        elif line.startswith("+") and not line.startswith("+++"):
            if cur:
                nums.add(cur)
            cur += 1
        elif line.startswith(" ") or line.startswith("\\"):
            cur += 1
    return nums


def _walk_class(node: ast.AST, cls: str = ""):
    """遍历 AST 并携带当前所在类名（局部变量记为空串）。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.ClassDef):
            yield from _walk_class(child, child.name)
        else:
            yield child, cls
            yield from _walk_class(child, cls)


def _new_declarations(tree: ast.Module, added: set[int]) -> dict[str, str]:
    """提取新增声明：字段名 → 所属类名；局部变量名 → 空串。

    getattr(self, "x", default) 也按字段声明处理——它是典型的假绑定形态。
    """
    out: dict[str, str] = {}
    for node, cls in _walk_class(tree):
        if getattr(node, "lineno", 0) not in added:
            continue
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = cls
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = ""
                elif (isinstance(target, ast.Attribute)
                      and isinstance(target.value, ast.Name)
                      and target.value.id == "self"):
                    out[target.attr] = cls
        elif (isinstance(node, ast.Call)
              and isinstance(node.func, ast.Name)
              and node.func.id == "getattr"
              and len(node.args) >= 2
              and isinstance(node.args[0], ast.Name)
              and node.args[0].id == "self"
              and isinstance(node.args[1], ast.Constant)
              and isinstance(node.args[1].value, str)):
            out[node.args[1].value] = cls
    return out


def _skip_serializer_lines(tree: ast.Module) -> set[int]:
    lines: set[int] = set()
    for fn in ast.walk(tree):
        if (isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef))
                and fn.name in _SERIALIZERS):
            for child in ast.walk(fn):
                lines.add(getattr(child, "lineno", 0))
    return lines


def _name_reads(tree: ast.Module) -> set[str]:
    return {
        n.id for n in ast.walk(tree)
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
    }


def _attr_reads(tree: ast.Module, field: str, receivers: set[str]) -> bool:
    if not receivers:
        return False
    skip = _skip_serializer_lines(tree)
    return any(
        isinstance(n, ast.Attribute)
        and isinstance(n.ctx, ast.Load)
        and n.attr == field
        and isinstance(n.value, ast.Name)
        and n.value.id in receivers
        and getattr(n, "lineno", 0) not in skip
        for n in ast.walk(tree)
    )


def _class_instance_names(tree: ast.Module, cls: str) -> set[str]:
    """找到 cls(...) 实例化 / 类型注解绑定的变量名。"""
    names: set[str] = set()
    if not cls:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            fn = node.value.func
            called = fn.attr if isinstance(fn, ast.Attribute) else (
                fn.id if isinstance(fn, ast.Name) else ""
            )
            if called == cls:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
        elif (isinstance(node, ast.AnnAssign)
              and isinstance(node.annotation, ast.Name)
              and node.annotation.id == cls
              and isinstance(node.target, ast.Name)):
            names.add(node.target.id)
    return names


def _dead_field_names(
    tree: ast.Module,
    old_code: str,
    new_code: str,
    project_root: str,
    file_path: str,
) -> list[str]:
    declared = _new_declarations(tree, _added_line_numbers(old_code, new_code))
    if not declared:
        return []
    local_names = _name_reads(tree)
    dead: list[str] = []
    for name, cls in declared.items():
        if not cls:
            # 局部变量的作用域是本文件，跨文件同名不算消费者
            if name in local_names:
                continue
            dead.append(name)
            continue
        # 字段的同文件消费者：self.<field>（排除序列化方法）
        if _attr_reads(tree, name, {"self"}):
            continue
        # 跨文件消费者：同类实例的 <instance>.<field> 读取
        hd = False
        for path in _iter_production_py(Path(project_root)):
            try:
                other = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
            except (SyntaxError, OSError):
                continue
            receivers = _class_instance_names(other, cls)
            if _attr_reads(other, name, receivers):
                hd = True
                break
        if not hd:
            dead.append(name)
    return dead
