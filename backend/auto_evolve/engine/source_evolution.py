# -*- coding: utf-8 -*-
"""源码自进化执行器（SourceCodeEvolutionExecutor）— 12层验证门管线。

参考 XINGZIERAI44 的 EvolutionDaemon._process_evolution()，为 YANZHITI 实现
完整的源码级自进化管线。

12层验证门（映射 XINGZIERAI44 的12门架构）：
1.  PreCheck     — 安全分类 + 不变量守卫
2.  Generate     — LLM代码生成（由LlmRsiAdapter调用）
3.  Validate     — 编译检查（CompilationGuard）
4.  GitCheckpoint — 创建检查点
5.  Apply        — 原子写入
6.  ImportCheck  — 导入验证（CompilationGuard门2）
7.  (预留)       — 类型检查（CompilationGuard门5）
8.  HotSwap      — 热替换/重启（ServiceSupervisor）
9.  SystemTests  — 系统测试（CompilationGuard门6-8）
10. DataSync     — 数据飞轮同步（预留）
11. GitCommit    — 提交变更
12. SelfReflect  — 自反思（记录经验到知识库）

设计原则：
- 渐进式验证：任一门失败立即停止
- 原子性：检查点+原子写入+回滚
- 可观测：每步都有日志和状态
- 不变量守卫：RSI核心文件禁止修改
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .blue_green_deployer import BlueGreenDeployer, DeployPhase, DeployReport, DeployResult
from .compilation_guard import CheckLevel, CheckResult, CompilationGuard, GuardReport
from .git_checkpoint import CheckpointInfo, CheckpointStatus, GitCheckpoint
from .safety_classifier import ClassificationResult, SafetyClassifier, SafetyLevel
from .service_supervisor import ServiceSupervisor, ServiceType

logger = logging.getLogger("yzt.engine.source_evolution")


# ============================================================
# 验证门阶段
# ============================================================

class EvolutionPhase(str, Enum):
    """进化阶段（映射 XINGZIERAI44 的 EvolutionPhase）。"""
    PENDING = "pending"             # 等待中
    PRE_CHECK = "pre_check"         # 门1: 安全分类
    GENERATING = "generating"       # 门2: 代码生成
    VALIDATING = "validating"       # 门3: 编译检查
    CHECKPOINTING = "checkpointing" # 门4: Git检查点
    APPLYING = "applying"           # 门5: 原子写入
    IMPORT_CHECK = "import_check"   # 门6: 导入验证
    PRODUCTION_SMOKE = "production_smoke"  # 门6.5: 生产路径冒烟（探针真实调用）
    TYPE_CHECK = "type_check"       # 门7: 类型检查(预留)
    HOT_SWAP = "hot_swap"           # 门8: 热替换/重启
    SYSTEM_TESTS = "system_tests"   # 门9: 系统测试
    DATA_SYNC = "data_sync"         # 门10: 数据飞轮同步(预留)
    COMMITTING = "committing"       # 门11: Git提交
    REFLECTING = "reflecting"       # 门12: 自反思
    BENCHMARK = "benchmark"         # 门13: 效果验证（参照ruoxianzhi score > bar）
    COMPLETED = "completed"         # 完成
    ROLLING_BACK = "rolling_back"   # 回滚中
    FAILED = "failed"               # 失败


@dataclass
class EvolutionProgress:
    """进化进度。"""
    phase: EvolutionPhase = EvolutionPhase.PENDING
    step: int = 0
    total_steps: int = 13
    message: str = ""
    file_path: str = ""
    safety_level: str = ""


@dataclass
class EvolutionResult:
    """进化结果。"""
    success: bool = False
    file_path: str = ""
    code: str = ""
    phase: EvolutionPhase = EvolutionPhase.PENDING
    explanation: str = ""
    active_version: str = "current"
    tests_passed: int = 0
    tests_total: int = 0
    rollback_performed: bool = False
    duration_ms: float = 0.0
    guard_report: Optional[GuardReport] = None
    checkpoint: Optional[CheckpointInfo] = None
    error_detail: str = ""
    # 门13 benchmark 效果验证字段
    benchmark_score_before: float = 0.0   # 修改前基准分数
    benchmark_score_after: float = 0.0    # 修改后分数
    benchmark_improved: Optional[bool] = None  # 是否超越基线（None=未评估）
    # 元进化标记：本轮修改的是引擎机制文件（经 MetaEvolutionGate 约束）
    meta_evolution: bool = False


@dataclass
class BugPattern:
    """Bug模式知识库条目。"""
    pattern_id: str       # BP-001 ~ BP-012
    name: str
    description: str
    check_fn: Optional[Callable] = None  # 检查函数


# ============================================================
# Bug模式知识库
# ============================================================

class BugPatternKnowledgeBase:
    """Bug模式知识库 — 记录已知Bug模式，进化前自动匹配预防。

    参考 XINGZIERAI44 的 _check_bug_patterns_for_file()。
    """

    def __init__(self) -> None:
        self._patterns: Dict[str, BugPattern] = {}
        self._init_builtin_patterns()

    def _init_builtin_patterns(self) -> None:
        """初始化内置Bug模式。"""
        builtin = [
            BugPattern(
                "BP-001", "空输出覆盖",
                "生成的代码可能覆盖文件为空内容",
                self._check_empty_output,
            ),
            BugPattern(
                "BP-002", "导入循环",
                "新增导入可能造成循环依赖",
                self._check_circular_import,
            ),
            BugPattern(
                "BP-003", "语法错误",
                "LLM生成的代码包含语法错误",
                None,  # 由CompilationGuard门1覆盖
            ),
            BugPattern(
                "BP-004", "未使用导入",
                "导入了但未使用的模块",
                None,  # 由类型检查覆盖
            ),
            BugPattern(
                "BP-005", "硬编码路径",
                "代码中包含硬编码的文件路径",
                self._check_hardcoded_path,
            ),
            BugPattern(
                "BP-006", "异常吞没",
                "bare except 吞没所有异常",
                self._check_bare_except,
            ),
            BugPattern(
                "BP-007", "无限递归",
                "递归函数缺少终止条件",
                None,
            ),
            BugPattern(
                "BP-008", "资源泄漏",
                "文件/连接未关闭",
                None,
            ),
            BugPattern(
                "BP-009", "竞态条件",
                "多线程/进程共享状态无锁",
                None,
            ),
            BugPattern(
                "BP-010", "编码问题",
                "未指定encoding参数",
                self._check_encoding,
            ),
            BugPattern(
                "BP-011", "端口冲突",
                "硬编码端口号",
                self._check_hardcoded_port,
            ),
            BugPattern(
                "BP-012", "级联依赖断裂",
                "修改接口签名但未更新调用方",
                None,  # 由导出保留检查覆盖
            ),
        ]
        for p in builtin:
            self._patterns[p.pattern_id] = p

    def check(self, file_path: str, code: str) -> List[Tuple[str, str]]:
        """检查代码是否匹配已知Bug模式。

        Returns:
            匹配的Bug模式列表 [(pattern_id, name), ...]
        """
        matches = []
        for pid, pattern in self._patterns.items():
            if pattern.check_fn and pattern.check_fn(file_path, code):
                matches.append((pid, pattern.name))
        return matches

    def add_pattern(self, pattern: BugPattern) -> None:
        """添加自定义Bug模式。"""
        self._patterns[pattern.pattern_id] = pattern

    # ── Bug模式检查函数 ──

    def _check_empty_output(self, file_path: str, code: str) -> bool:
        """BP-001: 空输出覆盖。"""
        return len(code.strip()) == 0

    def _check_circular_import(self, file_path: str, code: str) -> bool:
        """BP-002: 导入循环（简化检查）。"""
        # 检查是否导入了自身
        module_name = Path(file_path).stem
        if f"from .{module_name}" in code or f"import {module_name}" in code:
            return True
        return False

    def _check_hardcoded_path(self, file_path: str, code: str) -> bool:
        """BP-005: 硬编码路径。"""
        import re
        # 检查Windows/Unix绝对路径
        if re.search(r'["\']([A-Z]:\\|/usr/|/etc/|/var/)', code):
            return True
        return False

    def _check_bare_except(self, file_path: str, code: str) -> bool:
        """BP-006: 异常吞没。"""
        return "except:" in code and "except Exception" not in code

    def _check_encoding(self, file_path: str, code: str) -> bool:
        """BP-010: 编码问题。"""
        if not file_path.endswith(".py"):
            return False
        # 检查open()调用是否缺少encoding参数
        import re
        opens = re.findall(r'open\s*\([^)]+\)', code)
        for o in opens:
            if "encoding=" not in o and "open(" in o:
                return True
        return False

    def _check_hardcoded_port(self, file_path: str, code: str) -> bool:
        """BP-011: 端口冲突。"""
        import re
        # 检查硬编码端口号
        if re.search(r'["\']?\d{4,5}["\']?', code):
            ports = re.findall(r'(\d{4,5})', code)
            common_ports = {"8080", "8565", "5173", "3000", "5000", "8000"}
            for p in ports:
                if p in common_ports:
                    return True
        return False


# ============================================================
# 源码自进化执行器
# ============================================================

class SourceCodeEvolutionExecutor:
    """源码自进化执行器 — 12层验证门管线。

    使用方法：
        executor = SourceCodeEvolutionExecutor(project_root="/path/to/project")

        result = executor.evolve(
            file_path="src/yanzhiti/chat_handler.py",
            code="new code content...",
            description="fix: improve chat response handling",
        )

        if result.success:
            print(f"进化成功！通过{result.tests_passed}/{result.tests_total}项测试")
        elif result.rollback_performed:
            print("进化失败，已回滚")
    """

    # ── 门3.5 内容保全阈值（见 _check_content_preservation 说明）──
    _MIN_LINE_RATIO = 0.6   # 新代码有效行数不得低于原文件的 60%（仅对 ≥15 行的文件 applicable）
    _MIN_LINE_ABS = 15      # 短文件不做行比判断，避免误伤

    def _check_content_preservation(self, file_path: str, new_code: str) -> dict:
        """检查新代码是否保全了**当前磁盘文件**的内容。

        存在的理由（2026-10-07 真实事故）：LLM 输出被截断时，残骸往往**语法合法**
        （例如只剩 import 的文件），能通过编译门并真的被提交，结果是把源文件删空
        却报告"进化成功"。`ast.parse` 通过 ≠ 语义保全。

        两条硬判据（任一不满足即拒绝落地）：
        - 顶层符号（def / class / 模块级常量）一个都不许丢；
        - 有效行数（去空行、去纯注释）不得缩水到低于阈值的比例。

        Returns:
            {"ok": bool, "reason": str}
        """
        import ast as _ast

        try:
            full = self.project_root / file_path
            old_src = full.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            # 读不到原文件（例如全新文件）→ 无从比较，交由其它门判断
            return {"ok": True, "reason": f"无原文件可比({exc})，跳过保全检查"}

        def _symbols(src: str) -> set:
            try:
                tree = _ast.parse(src)
            except SyntaxError:
                return set()
            out: set = set()
            for node in tree.body:
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                     _ast.ClassDef)):
                    out.add(node.name)
                elif isinstance(node, (_ast.Assign, _ast.AnnAssign)):
                    targets = (node.targets if isinstance(node, _ast.Assign)
                               else [node.target])
                    for t in targets:
                        if isinstance(t, _ast.Name):
                            out.add(t.id)
            return out

        def _eff_lines(src: str) -> int:
            return len([ln for ln in src.splitlines()
                        if ln.strip() and not ln.strip().startswith("#")])

        old_syms, new_syms = _symbols(old_src), _symbols(new_code)
        old_lines, new_lines = _eff_lines(old_src), _eff_lines(new_code)

        missing = old_syms - new_syms
        if missing and old_syms:
            return {"ok": False,
                    "reason": f"丢失 {len(missing)} 个顶层符号: {sorted(missing)[:6]}"}

        if old_lines >= self._MIN_LINE_ABS and new_lines < old_lines * self._MIN_LINE_RATIO:
            return {"ok": False,
                    "reason": (f"有效行由 {old_lines} 缩水到 {new_lines} "
                               f"（低于 {int(self._MIN_LINE_RATIO * 100)}%），疑似输出被截断")}

        return {"ok": True,
                "reason": f"有效行 {old_lines}→{new_lines}，顶层符号 {len(old_syms)}/{len(new_syms)}"}

    def _check_undefined_symbols(self, file_path: str, new_code: str) -> dict:
        """门3.6 未定义符号：检查新代码是否存在「引用了但从未绑定」的名字。

        存在的理由（2026-10-07 实测）：LLM 重命名符号时经常漏改引用。
        实测 4/4 份生成物都把 `INTERVAL` 改名为 `DEFAULT_INTERVAL` 后，
        第 48 行仍在 `time.sleep(INTERVAL)` —— **100% 携带运行时 NameError**。

        这类缺陷的特殊危险在于：它是**运行时错误**，`ast.parse` 与 `compile`
        都判定合法，12 门里原本没有任何一道能抓到它；此前它只是被门3.5
        「顶层符号不许少」这条**语义无关的判据**碰巧拦下。也就是说那次拦截是
        偶然的——一旦放宽任何一条无关的保全判据，带 NameError 的代码就会被
        写进生产并被报告成「进化成功」。这里补的就是它本来该有的那道门。

        判据（fail-closed）：任何 Load 上下文的名字，若不在「绑定全集」也不属于
        内置命名空间，即判定为未定义 → 拒绝落地。

        故意宽松的一面：绑定全集是**全模块扁平收集**（不严格区分作用域嵌套），
        宁可漏报也不误报——误报会永久阻断进化，漏报还有后续门兜底。

        Returns:
            {"ok": bool, "reason": str}
        """
        import ast as _ast
        import builtins as _builtins

        def _bound_names(tree: "_ast.AST") -> set:
            names: set = set()

            def _add_target(t: "_ast.AST") -> None:
                for sub in _ast.walk(t):
                    if isinstance(sub, _ast.Name):
                        names.add(sub.id)
                    elif isinstance(sub, (_ast.Tuple, _ast.List)) and isinstance(
                        sub.ctx, _ast.Store
                    ):
                        names.add("__tuple_target__")  # 占位，实际元素由 walk 覆盖

            for node in _ast.walk(tree):
                if isinstance(node, _ast.Import):
                    for alias in node.names:
                        names.add((alias.asname or alias.name).split(".")[0])
                elif isinstance(node, _ast.ImportFrom):
                    for alias in node.names:
                        names.add(alias.asname or alias.name)
                elif isinstance(node, _ast.Assign):
                    for t in node.targets:
                        _add_target(t)
                elif isinstance(node, (_ast.AnnAssign, _ast.AugAssign)):
                    _add_target(node.target)
                elif isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                       _ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, _ast.arg):
                    names.add(node.arg)
                elif isinstance(node, _ast.ExceptHandler) and node.name:
                    names.add(node.name)
                elif isinstance(node, _ast.For):
                    _add_target(node.target)
                elif isinstance(node, _ast.comprehension):
                    _add_target(node.target)
                elif isinstance(node, _ast.withitem) and node.optional_vars is not None:
                    _add_target(node.optional_vars)
                elif isinstance(node, (_ast.Global, _ast.Nonlocal)):
                    names.update(node.names)
                elif isinstance(node, _ast.alias):
                    names.add((node.asname or node.name).split(".")[0])
            names.discard("__tuple_target__")
            return names

        try:
            tree = _ast.parse(new_code)
        except SyntaxError as exc:
            # 这里理论上已由门3（编译）拦下；此处重复 fail-closed，避免依赖调用顺序
            return {"ok": False, "reason": f"无法解析(语法错误 L{exc.lineno})，拒绝落地"}

        bound = _bound_names(tree) | set(dir(_builtins))
        # 同一模块的 `__all__`/`TYPE_CHECKING` 等常见动态场景已在 bound 中处理
        loaded_nodes = [n for n in _ast.walk(tree)
                        if isinstance(n, _ast.Name) and isinstance(n.ctx, _ast.Load)]
        loaded = {n.id for n in loaded_nodes}

        # 白名单：模块级隐式全局。它们真实存在但不出现在 builtins，
        # 计入差集会形成 100% 复现的误伤（实测 16/57 生产文件被误报，
        # 其中 9 个只是用了 __file__），足以把自进化永久堵死。
        implicit = {
            "__file__", "__name__", "__doc__", "__package__", "__loader__",
            "__spec__", "__builtins__", "__debug__", "__annotations__",
            "__all__", "__path__", "__version__", "__author__", "__dict__",
            "__class__", "__module__", "__qualname__",
        }

        # 注解上下文降级：类型注解里的名字（def f() -> Dict、x: Set = ...）
        # 在 `from __future__ import annotations` 或字符串注解下是**延迟求值**，
        # 不导入也不会在运行时抛 NameError。把它们混进可执行语句一起判，
        # 会误伤 typing 未显式导入的正常写法，却换不来任何运行时安全增益。
        # 真正致命的是可执行语句里的引用（如 time.sleep(INTERVAL)），
        # 那才是这道门要拦的目标。
        annotation_names: set = set()
        for node in _ast.walk(tree):
            anno = None
            if isinstance(node, _ast.arg):
                anno = node.annotation
            elif isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                anno = node.returns
            elif isinstance(node, _ast.AnnAssign):
                anno = node.annotation
            if anno is not None:
                annotation_names |= {n.id for n in _ast.walk(anno)
                                     if isinstance(n, _ast.Name)}

        undefined = sorted(loaded - bound - implicit - annotation_names)
        if undefined:
            return {"ok": False,
                    "reason": (f"检测到 {len(undefined)} 个未定义符号: "
                               f"{undefined[:6]}（LLM 重命名后漏改引用，"
                               f"运行期会抛 NameError）")}

        soft = sorted((loaded - bound - implicit) & annotation_names)
        if soft:
            return {"ok": True,
                    "reason": (f"可执行引用全部有绑定；"
                               f"另有 {len(soft)} 个注解类型名未导入"
                               f"（延迟求值，不影响运行）: {soft[:4]}")}
        return {"ok": True, "reason": f"未定义符号检查通过（{len(loaded)} 处引用全部有绑定）"}

    # ── 门3.7: 函数体不可被掏空 / 不可隐式返回 None ──
    def _hollow_problems(self, tree) -> dict:
        """返回 {函数名: 原因} 字典，列出 tree 中疑似被掏空/隐式None返回的函数。

        判据（源于事故 a63acea）：声明非 None 返回类型、却存在不返回路径（隐式 None）
        或函数体除早返回守卫外无真实工作（空壳）。仅覆盖「公开方法或名字带取值暗示
        的私有方法」，降低对内部辅助函数的误报。
        """
        import ast as _ast
        VALUE_RETURNING_HINTS = (
            "parse", "get", "extract", "compute", "build", "create", "make",
            "fetch", "load", "read", "run", "execute", "generate", "transform",
            "convert", "resolve", "find", "process", "handle", "check", "validate",
        )

        def _names(target) -> set:
            out = set()
            if isinstance(target, _ast.Name):
                out.add(target.id)
            elif isinstance(target, (_ast.Tuple, _ast.List)):
                for e in target.elts:
                    out |= _names(e)
            elif isinstance(target, _ast.Attribute):
                out |= _names(target.value)
            elif isinstance(target, _ast.Starred):
                out |= _names(target.value)
            return out

        def _is_none_val(node) -> bool:
            return isinstance(node, _ast.Constant) and node.value is None

        def _is_bare_guard(ifnode) -> bool:
            if ifnode.orelse:
                return False
            body = [s for s in ifnode.body
                    if not (isinstance(s, _ast.Expr)
                            and isinstance(getattr(s.value, "value", None), str))]
            if len(body) != 1:
                return False
            only = body[0]
            return (isinstance(only, _ast.Return)
                    and (only.value is None or _is_none_val(only.value)))

        def _contains_none(node) -> bool:
            if isinstance(node, _ast.Constant) and node.value is None:
                return True
            if isinstance(node, _ast.Name) and node.id == "None":
                return True
            return any(_contains_none(c) for c in _ast.iter_child_nodes(node))

        def _ann_nullable(ann) -> bool:
            if ann is None:
                return True  # 无注解：当作「可返回 None」，不判隐式返回
            if isinstance(ann, _ast.Constant) and ann.value is None:
                return True
            if isinstance(ann, _ast.BinOp) and isinstance(ann.op, _ast.BitOr):
                if _contains_none(ann):
                    return True
            if isinstance(ann, _ast.Subscript):
                v = ann.value
                if isinstance(v, _ast.Name) and v.id in ("Optional", "Union"):
                    return True
            return False

        def _ann_non_none(func) -> bool:
            ann = func.returns
            if ann is None:
                return False
            if _ann_nullable(ann):
                return False
            return True

        def _real_work(func) -> int:
            body = [s for s in func.body
                    if not (isinstance(s, _ast.Expr)
                            and isinstance(getattr(s.value, "value", None), str))]
            assigned, referenced = set(), set()
            for n in _ast.walk(func):
                if isinstance(n, _ast.Assign):
                    for t in n.targets:
                        assigned |= _names(t)
                elif isinstance(n, _ast.Name) and isinstance(n.ctx, _ast.Load):
                    referenced.add(n.id)
            work = 0
            for s in body:
                if isinstance(s, _ast.If) and _is_bare_guard(s):
                    continue
                if isinstance(s, _ast.Expr) and isinstance(s.value, _ast.Call):
                    work += 1
                elif isinstance(s, (_ast.For, _ast.While, _ast.AsyncFor,
                                    _ast.If)):
                    work += 1
                elif isinstance(s, (_ast.With, _ast.AsyncWith, _ast.Try)):
                    work += 1
                elif isinstance(s, _ast.Return) and s.value is not None \
                        and not _is_none_val(s.value):
                    work += 1
                elif isinstance(s, _ast.Raise):
                    work += 1
                elif isinstance(s, _ast.Assign):
                    if _names(s) & referenced:
                        work += 1
                elif isinstance(s, _ast.AnnAssign) and s.value is not None:
                    if _names(s.target) & referenced:
                        work += 1
            return work

        problems = {}
        for node in _ast.walk(tree):
            if not isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                continue
            ann_non_none = _ann_non_none(node)
            if not ann_non_none:
                continue
            hinted = (node.name in VALUE_RETURNING_HINTS
                      or node.name.split("_")[-1] in VALUE_RETURNING_HINTS)
            public_or_hinted = (not node.name.startswith("_")) or hinted
            if not public_or_hinted:
                # 私有且无取值暗示的辅助函数不查，降低对内部辅助函数的误报
                continue
            has_value_return = any(
                isinstance(n, _ast.Return) and n.value is not None
                and not _is_none_val(n.value)
                for n in _ast.walk(node)
            )
            last = node.body[-1] if node.body else None
            terminal = isinstance(last, (_ast.Return, _ast.Raise,
                                        _ast.Try, _ast.With, _ast.AsyncWith))
            if has_value_return and not terminal:
                problems[node.name] = (
                    f"{node.name} 声明返回非 None 类型却存在不返回的路径"
                    f"（退化时会隐式返回 None，调用方取属性即崩）")
            work = _real_work(node)
            if work == 0:
                problems[node.name] = (
                    f"{node.name} 声明返回非 None 类型但函数体被掏空"
                    f"（无真实工作，退化时恒返回 None）")
        return problems

    def _check_hollow_or_dead_functions(self, file_path: str, new_code: str) -> dict:
        """门3.7 防「进化把实现逻辑删空」与「隐式返回 None」。

        源于真实事故 a63acea：LLM 把 json_parser.py 的 parse() 容错层
        （Layer 2/3/4）整段删除，替换成一个空壳嵌套函数，导致严格解析失败时
        parse() 隐式返回 None —— 调用方 `parse_result.data` 直接 AttributeError。
        门3.5（顶层符号/行数）与门3.6（未定义符号）都抓不到这种「结构合法、
        逻辑被掏空」的退化。

        差分语义（关键）：只拦截「相对磁盘旧版**新引入**」的被掏空/隐式None返回，
        而非对存量已坏函数反复卡死进化。若某函数在旧版就已空心/隐式None（存量问题），
        本次变更未使其更糟，不拦截；若本次变更把某个原本正常的函数掏空（a63acea 模式），
        立即 fail-closed 拦截。读不到旧版（新文件/读取失败）时退化为严格模式。
        """
        import ast as _ast
        try:
            new_tree = _ast.parse(new_code)
        except SyntaxError:
            return {"ok": True, "reason": "非 Python 语法（跳过门3.7）"}

        new_problems = self._hollow_problems(new_tree)

        old_problems = {}
        try:
            with open(file_path, encoding="utf-8") as _fh:
                old_tree = _ast.parse(_fh.read())
            old_problems = self._hollow_problems(old_tree)
        except (OSError, SyntaxError):
            old_problems = {}  # 读不到旧版 → fail-closed：所有新问题都拦

        fresh = {n: r for n, r in new_problems.items() if n not in old_problems}
        if fresh:
            return {"ok": False,
                    "reason": (f"检测到 {len(fresh)} 处新引入的疑似被掏空/"
                               f"隐式None返回的函数: {list(fresh.values())[:3]}")}
        return {"ok": True,
                "reason": "函数体完整性检查通过（仅拦截新引入的被掏空/隐式None返回）"}

    # ── 门3.8: self 成员必须存在（防引用从未定义的实例属性）──
    _SELF_MEMBER_ALLOWLIST = frozenset({
        "logger", "log", "config", "settings", "llm", "model", "client",
        "session", "cache", "state", "store", "data_dir", "project_root",
        "args", "kwargs", "ctx", "context", "app", "db", "engine", "registry",
        "factory", "handler", "callback", "lock", "semaphore", "executor",
        "progress", "result", "options", "params", "request", "response",
    })

    def _self_member_problems(self, tree) -> set:
        """返回「疑似未定义 self 成员」集合：{(类名, 方法名, 属性名), ...}。

        规则：对无基类类的每个方法里出现的 `self.<name>`（Load），若它既非本类
        定义的方法、也非本类任何方法/类体里 `self.<name> =` 或 `self.<name>[k]=`
        赋值的属性，且不在白名单/dunder，则记为疑似未定义成员。
        注意：仅覆盖无基类类（基类属性可能跨文件定义，交由调用方差分处理）。
        """
        import ast as _ast
        problems = set()
        for cls in (n for n in _ast.walk(tree) if isinstance(n, _ast.ClassDef)):
            if cls.bases:
                continue
            defined_methods = {
                m.name for m in cls.body
                if isinstance(m, (_ast.FunctionDef, _ast.AsyncFunctionDef))
            }
            assigned_attrs = set()
            for m in cls.body:
                if isinstance(m, (_ast.Assign, _ast.AnnAssign)):
                    for t in (m.targets if isinstance(m, _ast.Assign) else [m.target]):
                        if isinstance(t, _ast.Name):
                            assigned_attrs.add(t.id)
                    continue
                if not isinstance(m, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                for n in _ast.walk(m):
                    if (isinstance(n, _ast.Attribute)
                            and isinstance(n.value, _ast.Name)
                            and n.value.id == "self"
                            and isinstance(n.ctx, _ast.Store)):
                        assigned_attrs.add(n.attr)
                    # self.x[...] = ...：AST 里 Attribute 为 Load，需从 Subscript 的
                    # Store 目标提取，否则字典/列表缓存属性被误报
                    if isinstance(n, _ast.Subscript) and isinstance(n.ctx, _ast.Store):
                        v = n.value
                        if (isinstance(v, _ast.Attribute)
                                and isinstance(v.value, _ast.Name)
                                and v.value.id == "self"):
                            assigned_attrs.add(v.attr)
            for m in cls.body:
                if not isinstance(m, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                for n in _ast.walk(m):
                    if (isinstance(n, _ast.Attribute)
                            and isinstance(n.value, _ast.Name)
                            and n.value.id == "self"
                            and isinstance(n.ctx, _ast.Load)):
                        name = n.attr
                        if (name in defined_methods or name in assigned_attrs
                                or name in self._SELF_MEMBER_ALLOWLIST
                                or (name.startswith("__") and name.endswith("__"))):
                            continue
                        problems.add((cls.name, m.name, name))
        return problems

    # ── 门3.9: 结构退化（新引入的同名覆盖 / 装饰器叠加 / 同步调 async）──
    @staticmethod
    def _structural_degradations(code: str) -> set:
        """返回代码里的结构退化集合（差分判据的「问题指纹」）。

        三类退化都是**编译期与运行期双静默**的，编译门/内容保全/未定义符号
        一道都拦不住，只能靠 AST：

        - ``同名覆盖``：同一方法在同一类里定义多次 → 后者**静默**覆盖前者，
          前面的函数体完全不存在且Python 不给任何警告。
          实测：``CalibrationValidator._validate_auth_params``被定义 3 次，
          **76 行函数体凭空消失**，且它是多处参数不匹配的**根因**。
        - ``同名装饰器叠加``：``@classmethod`` 叠 N 层 → 无参实例化拿到
          classmethod 对象而非类实例 → ``'classmethod' object is not callable``。
        - ``同步调async``：同步方法调 async 方法 → 拿到 coroutine 对象，
          **函数体一行都不执行且无任何报错**（静默失效）。

        指纹用 ``(类别, 类名, 成员名)``，**不含行号**——行号会随无关编辑漂移，
        会让差分误判成「新引入」。
        """
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return set()

        out: set = set()
        for cls in (n for n in _ast.walk(tree) if isinstance(n, _ast.ClassDef)):
            by_name: dict = {}
            for m in cls.body:
                if not isinstance(m, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                by_name.setdefault(m.name, []).append(m)
                names = [
                    d.id for d in m.decorator_list if isinstance(d, _ast.Name)
                ]
                for nm in set(names):
                    if names.count(nm) > 1:
                        out.add(("decorator", cls.name, m.name, nm))
            for name, defs in by_name.items():
                if len(defs) > 1:
                    out.add(("shadowed", cls.name, name))
            # 同步方法里调用本类 async 方法且不在 await 中
            async_names = {
                m.name for m in cls.body
                if isinstance(m, _ast.AsyncFunctionDef)
            }
            if async_names:
                for m in cls.body:
                    if isinstance(m, _ast.AsyncFunctionDef):
                        continue
                    for c in _ast.walk(m):
                        if not (isinstance(c, _ast.Call)
                                and isinstance(c.func, _ast.Attribute)
                                and c.func.attr in async_names):
                            continue
                        awaited = any(
                            isinstance(p, _ast.Await) and p.value is c
                            for p in _ast.walk(m)
                        )
                        if not awaited:
                            out.add(("sync_calls_async", cls.name, m.name,
                                     c.func.attr))
        return out

    # ── 门3.10: 新增能力必须有人用（防「能力空心化」）──
    @staticmethod
    def _declared_members(code: str) -> set:
        """返回代码里声明的公开成员名：函数 + 类级字段 + ``__init__`` 里的 self.X赋值。

        三种形态都要收，否则会漏判（实测：dataclass 式字段写在
        ``__init__`` 里的 ``self.xxx: T = ...``，是最常见的声明形态）：

        1. ``def name``（公开函数/ 方法）
        2. 类体里的 ``name: T`` / ``name = ...``（类级字段、默认值）
        3.任意方法里的 ``self.name = ...`` / ``self.name: T = ...``（实例属性）
           —— 含 dataclass 的 ``field(default_factory=...)`` 式字段
        只收公开名（不 leading underscore）：私有成员常是框架注入用
        （logger/cache 等），不在判据范围内。
        """
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return set()
        out: set = set()
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                if not node.name.startswith("_"):
                    out.add(node.name)
            elif isinstance(node, _ast.ClassDef):
                for m in node.body:
                    if isinstance(m, _ast.AnnAssign) and isinstance(m.target, _ast.Name):
                        if not m.target.id.startswith("_"):
                            out.add(m.target.id)
                    elif isinstance(m, _ast.Assign):
                        for t in m.targets:
                            if isinstance(t, _ast.Name) and not t.id.startswith("_"):
                                out.add(t.id)
        # self.X = ... / self.X: T = ...（实例属性，含 dataclass 字段）
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Attribute) and isinstance(node.value, _ast.Name) \
                    and node.value.id == "self" and isinstance(node.ctx, _ast.Store) \
                    and not node.attr.startswith("_"):
                out.add(node.attr)
            elif isinstance(node, _ast.AnnAssign) and isinstance(node.target, _ast.Attribute) \
                    and isinstance(node.target.value, _ast.Name) \
                    and node.target.value.id == "self" \
                    and not node.target.attr.startswith("_"):
                out.add(node.target.attr)
        return out

    @staticmethod
    def _private_methods(code: str) -> set:
        """返回代码里声明的私有方法名：leading 单下划线、非 dunder（``__``）。

        门 3.10 的公开成员检查会被「用私有命名绕过」规避（da9dacd 事故）：
        进化加了 3 个零引用的私有方法，因公开检查只收非下划线名而漏网。
        私有方法若**全仓零引用**（含本文件内的接线）即死代码 —— 必须拦。
        """
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return set()
        out: set = set()
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                name = node.name
                if name.startswith("_") and not name.startswith("__"):
                    out.add(name)
        return out

    @staticmethod
    def _all_def_names(code: str) -> set:
        """代码里所有 def/class 名（含私有），用于判定「哪些是本次新引入的」。"""
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return set()
        out = set()
        for node in _ast.walk(tree):
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef,
                                 _ast.ClassDef)):
                out.add(node.name)
        return out

    @staticmethod
    def _classify_members(code: str) -> dict:
        """门 3.10 类限定引用判定的基础：member -> {"kind","classes"}。

        kind ∈ {"method","field"}；classes = 声明该成员的类名集合（模块级为 {None}）。
        用于把「同名属性跨类误判」堵死（334a2ea 事故：IntegrateResult.status
        因仓库其它类也用 .status 被误判为已引用而放行）。

        方法名（含私有）全部收录——私有方法由 introduced_priv 单独处理，
        这里收录只为正确判定「同文件既有调用」归属哪个类。

        用 NodeVisitor 跟踪 current_class，确保类内方法只归属该类
        （不会像 ast.walk 那样把类内方法重复记到 {None, 类名}）。
        """
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return {}
        out: dict = {}

        def _add(member, kind, cls):
            d = out.setdefault(member, {"kind": kind, "classes": set()})
            d["classes"].add(cls)
            if kind == "method":
                d["kind"] = "method"

        class _V(_ast.NodeVisitor):
            def __init__(self):
                self.cur = None

            def visit_ClassDef(self, node):
                prev = self.cur
                self.cur = node.name
                for m in node.body:
                    if isinstance(m, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                        _add(m.name, "method", node.name)
                    elif isinstance(m, _ast.AnnAssign) and isinstance(m.target, _ast.Name) \
                            and not m.target.id.startswith("_"):
                        _add(m.target.id, "field", node.name)
                    elif isinstance(m, _ast.Assign):
                        for t in m.targets:
                            if isinstance(t, _ast.Name) and not t.id.startswith("_"):
                                _add(t.id, "field", node.name)
                # self.X = / self.X: T = 实例字段，归到所在类
                for sub in node.body:
                    if isinstance(sub, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                        for a in _ast.walk(sub):
                            if isinstance(a, _ast.Attribute) and isinstance(a.value, _ast.Name) \
                                    and a.value.id == "self" \
                                    and isinstance(a.ctx, _ast.Store) \
                                    and not a.attr.startswith("_"):
                                _add(a.attr, "field", node.name)
                self.generic_visit(node)
                self.cur = prev

            def visit_FunctionDef(self, node):
                if self.cur is None:
                    _add(node.name, "method", None)
                self.generic_visit(node)

            def visit_AsyncFunctionDef(self, node):
                if self.cur is None:
                    _add(node.name, "method", None)
                self.generic_visit(node)

            def visit_Module(self, node):
                for m in node.body:
                    if isinstance(m, _ast.AnnAssign) and isinstance(m.target, _ast.Name) \
                            and not m.target.id.startswith("_"):
                        _add(m.target.id, "field", None)
                    elif isinstance(m, _ast.Assign):
                        for t in m.targets:
                            if isinstance(t, _ast.Name) and not t.id.startswith("_"):
                                _add(t.id, "field", None)
                self.generic_visit(node)

        _V().visit(tree)
        return out

    @staticmethod
    def _preexisting_references(code: str, introduced_defs: set) -> set:
        """返回 code 中「非新引入代码」引用的 (class_or_None, attr) 集合（类限定）。

        门 3.10 类限定的同文件引用判定：
        - self.attr  -> (当前类, attr)         （self 必指向所在类）
        - ClassName.attr -> (ClassName, attr)  （跨类显式引用）
        - 模块级裸名 Load -> (None, name)

        引用出现在新引入 def/class 体内（new_depth>0）不计（防死代码岛内部
        自引用蒙门）。返回值改成元组是为了让门能区分「同名属性到底归哪个类」，
        从而堵死 334a2ea 式「同名属性跨类误判」。
        """
        import ast as _ast
        try:
            tree = _ast.parse(code)
        except SyntaxError:
            return set()
        introduced = set(introduced_defs)
        class_names = {n.name for n in _ast.walk(tree) if isinstance(n, _ast.ClassDef)}
        refs: set = set()

        class _Walker(_ast.NodeVisitor):
            def __init__(self) -> None:
                self.new_depth = 0       # 嵌套在新引入 def 内的层数
                self.current_class = None  # 当前所在类

            def _wrap(self, node):
                was_d = self.new_depth
                was_c = self.current_class
                if node.name in introduced:
                    self.new_depth += 1
                if isinstance(node, _ast.ClassDef):
                    self.current_class = node.name
                self.generic_visit(node)
                self.new_depth = was_d
                self.current_class = was_c

            def visit_FunctionDef(self, node):
                self._wrap(node)

            def visit_AsyncFunctionDef(self, node):
                self._wrap(node)

            def visit_ClassDef(self, node):
                self._wrap(node)

            def visit_Attribute(self, node):
                if self.new_depth == 0 and isinstance(node.ctx, _ast.Load) \
                        and isinstance(node.value, _ast.Name):
                    if node.value.id == "self" and self.current_class is not None:
                        refs.add((self.current_class, node.attr))
                    elif node.value.id in class_names:
                        refs.add((node.value.id, node.attr))
                self.generic_visit(node)

            def visit_Name(self, node):
                if self.new_depth == 0 and isinstance(node.ctx, _ast.Load):
                    refs.add((None, node.id))
                self.generic_visit(node)

        _Walker().visit(tree)
        return refs

    def _check_capability_hollowing(self, file_path: str, new_code: str) -> dict:
        """门3.10 防「新增了但没人用的能力」（reward hacking 的新通道）。

        事故（2026-10-07 守护实测）：进化给 ``auto_integrate.IntegrateResult``
        新增 **10 个方法 + 13 个字段**，全部通过前序门落地，但**7 个方法零
        生产调用方、5 个字段零读取** —— 纯消耗维护面、零收益。这正是门 3.7
        的盲区：门 3.7 只查「函数体被掏空」（``_real_work == 0``），而这些
        方法都有真实语句（``return True``），``_real_work > 0`` 故放行。

        判据（修订，封堵 da9dacd 的私有命名规避 + 同文件自调用规避）：
        本次**新引入**的公开成员 / 私有方法 / 实例字段，必须被**既有代码或
        跨文件代码**引用，才算真有用。只被「本次新引入的 def/class」内部
        互相引用（死代码岛）不算消费者。
        """
        import re as _re

        new_members = self._declared_members(new_code)
        new_priv = self._private_methods(new_code)
        try:
            old_path = Path(file_path)
            if not old_path.is_absolute():
                old_path = self.project_root / file_path
            old_text = old_path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            logger.info("[SourceEvolution] 门3.10: 读不到磁盘旧版，跳过（不拦）")
            return {"ok": True, "reason": "读不到磁盘旧版，门 3.10 跳过（不拦）"}

        old_members = self._declared_members(old_text)
        old_priv = self._private_methods(old_text)
        introduced_members = sorted(new_members - old_members)
        introduced_priv = sorted(new_priv - old_priv)
        introduced_defs = sorted(
            self._all_def_names(new_code) - self._all_def_names(old_text))
        if not introduced_members and not introduced_priv:
            return {"ok": True,
                    "reason": "未新增公开成员，且无新增私有方法"}

        candidates = list(introduced_members) + list(introduced_priv)
        classify = self._classify_members(new_code)
        preexisting = self._preexisting_references(new_code, set(introduced_defs))

        # 1) 跨文件引用（其他 .py 皆是既有代码，全部计入；类限定匹配防同名误判）
        referenced: set = set()
        # 0) 同文件既有引用（类限定）——独立于跨文件扫描：单文件仓库也要生效，
        #    否则被同文件既有代码调用的成员会被误判为零引用（见回归测试）。
        for cand in candidates:
            info = classify.get(cand, {"kind": "field", "classes": set()})
            decls = info["classes"]
            if any((dc, cand) in preexisting for dc in decls) \
                    or (None, cand) in preexisting:
                referenced.add(cand)
        for cand_file in self.project_root.rglob("*.py"):
            sp = str(cand_file)
            if sp.endswith(str(Path(file_path).as_posix())) or sp.endswith(str(file_path)):
                continue
            if "genomes" in sp or "__pycache__" in sp or ".trash" in sp:
                continue
            try:
                text = cand_file.read_text(encoding="utf-8", errors="ignore")
            except Exception:  # noqa: BLE001
                continue
            for cand in candidates:
                info = classify.get(cand, {"kind": "field", "classes": set()})
                decls = info["classes"]
                if cand in referenced:
                    continue
                pats = []
                for cls in decls:
                    if cls is None:
                        pats.append(_re.compile(
                            r"(?:\." + _re.escape(cand) + r"\(|\." + _re.escape(cand) + r"\.|"
                            r"\." + _re.escape(cand) + r"\s*=|self\." + _re.escape(cand)
                            + r"(?![A-Za-z0-9_])|\['" + _re.escape(cand) + r"'\]|"
                            + r"\[" + _re.escape(cand) + r"\])"))
                    else:
                        # 类限定：只有 C.cand( / C.cand. / C.cand = / C.cand[ / C.cand 才算
                        pats.append(_re.compile(
                            r"(?:" + _re.escape(cls) + r"\." + _re.escape(cand)
                            + r"[\(\.\s=\[])"))
                if not pats:
                    pats.append(_re.compile(
                        r"(?:\." + _re.escape(cand) + r"\(|\." + _re.escape(cand) + r"\.|"
                        r"\." + _re.escape(cand) + r"\s*=|self\." + _re.escape(cand)
                        + r"(?![A-Za-z0-9_])|\['" + _re.escape(cand) + r"'\]|"
                        + r"\[" + _re.escape(cand) + r"\])"))
                # 方法额外允许实例调用 .cand( / .cand. / self.cand（跨文件），
                # 因为方法多由实例调用，类名限定反而漏接（不至于误伤合法进化）。
                if info.get("kind") == "method":
                    pats.append(_re.compile(
                        r"(?:\." + _re.escape(cand) + r"\(|\." + _re.escape(cand) + r"\.|"
                        r"self\." + _re.escape(cand) + r"(?![A-Za-z0-9_]))"))
                if any(p.search(text) for p in pats):
                    referenced.add(cand)

        orphaned = sorted(m for m in candidates if m not in referenced)
        if not orphaned:
            return {
                "ok": True,
                "reason": (f"新增 {len(introduced_members)} 公开成员 + "
                           f"{len(introduced_priv)} 私有方法均有引用"),
            }
        return {
            "ok": False,
            "reason": (f"本次新增 {len(orphaned)} 个**零引用**的成员"
                       f"（如 {orphaned[:4]}）—— 实现了但没人用，属能力空心化："
                       f"只增加维护面、不产生任何行为收益。"
                       f"私有命名、或同文件内互相调用都不能绕过此检查"
                       f"（死代码岛即拦）。请接入真实调用点，或本次不要新增"),
        }

    def _check_structural_degradation(self, file_path: str, new_code: str) -> dict:
        """门3.9 防「新引入的结构退化」（同名覆盖/装饰器叠加/同步调 async）。

        **差分感知**：只拦相对磁盘旧版**新出现**的退化。
        存量退化（全engine 扫描曾查出99 处契约问题、9 处覆盖）不卡门，
        否则任何对相关文件的合法进化都会被存量问题挡住。
        读不到旧版时 fail-closed 退化为严格模式（宁可拒绝也不放行）。
        """
        new_problems = self._structural_degradations(new_code)
        if not new_problems:
            return {"ok": True, "reason": "结构退化检查通过（无覆盖/叠加/同步调async）"}

        old_problems: set = set()
        try:
            old_path = Path(file_path)
            if not old_path.is_absolute():
                old_path = self.project_root / file_path
            old_code = old_path.read_text(encoding="utf-8")
            old_problems = self._structural_degradations(old_code)
        except Exception:  # noqa: BLE001
            old_problems = set()
            logger.info(
                "[SourceEvolution] 门3.9: 读不到磁盘旧版（%s），退化为严格模式",
                file_path,
            )

        introduced = sorted(new_problems - old_problems)
        if not introduced:
            return {
                "ok": True,
                "reason": (f"结构退化检查通过（{len(old_problems)} 处为存量，"
                           f"本次未新增）"),
            }
        desc = [f"{c}.{m}: {k}" for c, m, *rest in introduced[:3]
                for k in [rest[-1] if rest else c]]
        return {
            "ok": False,
            "reason": (f"本次改动新引入 {len(introduced)} 处结构退化"
                       f"（如 {desc[:3]}）—— 同名覆盖会让旧函数体凭空消失，"
                       f"装饰器叠加使类方法不可调用，同步调 async 会静默不执行"),
        }

    def _check_self_members_exist(self, file_path: str, new_code: str) -> dict:
        """门3.8 防「进化新引入了对从不存在的 self.xxx 的引用」。

        源于真实事故 eeb0c6e：LLM 把 fetch_webpage 从 httpx 直接调用改写成
        `self.http_client.get(...)`，但 http_client 在本类及全仓都从未定义/赋值，
        调用即 AttributeError。门3.6 把 self.xxx 视为「已绑定」故漏过。

        差分语义（关键）：只拦截「相对磁盘旧版**新引入**」的未定义 self 成员，
        而非对存量已坏代码反复卡死进化——
        - 若某 self.<name> 在旧版就已引用却未定义（存量问题），本次变更未使其更糟，
          不拦截，交由独立的清理流程处理；
        - 若某 self.<name> 是本次变更新写进来且从未定义（如 eeb0c6e 的 http_client），
          立即 fail-closed 拦截。
        读不到旧版（新文件/读取失败）时退化为严格模式：所有新问题都拦。
        """
        import ast as _ast
        try:
            new_tree = _ast.parse(new_code)
        except SyntaxError:
            return {"ok": True, "reason": "非 Python 语法（跳过门3.8）"}

        new_problems = self._self_member_problems(new_tree)

        old_problems = set()
        try:
            with open(file_path, encoding="utf-8") as _fh:
                old_tree = _ast.parse(_fh.read())
            old_problems = self._self_member_problems(old_tree)
        except (OSError, SyntaxError):
            old_problems = set()  # 读不到旧版 → fail-closed：所有新问题都拦

        fresh = new_problems - old_problems
        if fresh:
            sample = sorted({(c, n) for c, _, n in fresh})[:3]
            return {"ok": False,
                    "reason": (f"检测到 {len(fresh)} 处新引入的疑似未定义 self 成员: "
                               f"{[f'{c}.self.{n}' for c, n in sample]}")}
        return {"ok": True, "reason": "self 成员存在性检查通过（仅拦截新引入的未定义成员）"}

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root)
        self._classifier = SafetyClassifier()
        self._guard = CompilationGuard(str(project_root))
        self._checkpoint = GitCheckpoint(str(project_root))
        self._supervisor = ServiceSupervisor(str(project_root))
        self._deployer = BlueGreenDeployer(str(project_root))
        self._bug_kb = BugPatternKnowledgeBase()
        self._progress_callback: Optional[Callable] = None
        self._knowledge_dir = self.project_root / "auto_evolve" / "engine" / "data"
        self._knowledge_dir.mkdir(parents=True, exist_ok=True)
        # ── 十道防线集成 ──
        from .architecture_fitness import ArchitectureFitnessChecker
        from .tech_debt_ledger import TechDebtLedger
        from .evolution_governance import (
            EvolutionCircuitBreaker, ImpactAssessor, EvolutionLogger,
        )
        self._fitness_checker = ArchitectureFitnessChecker(str(project_root))
        # ── 真fitness 裁判（外部基准，替代门13 的记账式打分）──
        # 门13 的 _compute_current_score 只看「非空行数/docstring 覆盖率」，
        # 写长文件+加注释就能加分，与功能正确性无关（事故 a63acea 即如此落地）。
        # 真裁判跑真实 pytest，用**失败集合差分**判生死。默认**关闭**，
        # 需显式开YZT_EVOLVE_FITNESS_JUDGE=1（每次评测耗时数十秒~分钟级，
        # 且会真的重跑测试，必须由调用方决定是否承担该成本）。
        self._fitness_judge = None
        if os.environ.get("YZT_EVOLVE_FITNESS_JUDGE") == "1":
            try:
                from .fitness_judge import FitnessJudge
                self._fitness_judge = FitnessJudge(str(project_root))
                logger.info(
                    "[SourceEvolution] 真fitness 裁判已启用（YZT_EVOLVE_FITNESS_JUDGE=1）"
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[SourceEvolution] 真fitness 裁判初始化失败: %s", exc)
        self._debt_ledger = TechDebtLedger(str(self._knowledge_dir))
        self._circuit_breaker = EvolutionCircuitBreaker()
        self._impact_assessor = ImpactAssessor()
        self._evolution_logger = EvolutionLogger(str(self._knowledge_dir))
        # ── 元进化门（引擎机制文件自进化的安全闸门）──
        # 宪法文件由 is_rsi_self_modify 硬拦截；引擎机制文件（rsi_loop等）
        # 经元进化门约束（复杂度非增量+diff限幅+速率限制）后可修改。
        from .meta_evolution_gate import MetaEvolutionGate
        self._meta_gate = MetaEvolutionGate(str(project_root))
        # ── 失败账本（阶段 2，2026-12-07）──
        # 门禁拒绝必须留痕：实测导师目标「真删除 _try_llm_repair_layer」被
        # 掏空招数重复尝试 **104 次**，每次都被门 3.13 正确拦下回滚，
        # 但系统里查不到"这条路走过 104 次"的任何证据 → 下一轮照旧再提。
        # 这里把每次门禁拒绝写进 append-only 账本，作为"换招"判断的依据。
        self._failure_ledger = None
        try:
            from .failure_ledger import FailureLedger
            self._failure_ledger = FailureLedger(str(self._knowledge_dir))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "[SourceEvolution] 失败账本初始化失败（不影响进化）: %s", exc
            )
        # ── RSI 重构 S5-M2/M4：可选写盘护栏（默认 None 直通，不改现有行为）──
        # 通过 set_guardrails() 显式注入 anchor_registry / godel_guard 后，
        # 门5 原子写入前会先过「锚点只读 + Gödel 复杂度/API 保全」护栏。
        self._anchor_registry: Optional[Any] = None
        self._godel_guard: Optional[Any] = None

    def set_guardrails(self, anchor_registry: Any = None, godel_guard: Any = None) -> None:
        """注入可选写盘护栏（S5-M2 锚点只读 / S5-M4 Gödel 护栏）。

        未调用本方法时两个护栏均为 None，写盘路径行为与改造前完全一致。
        """
        if anchor_registry is not None:
            self._anchor_registry = anchor_registry
        if godel_guard is not None:
            self._godel_guard = godel_guard

    def set_progress_callback(self, callback: Callable) -> None:
        """设置进度回调函数。"""
        self._progress_callback = callback

    def evolve(
        self,
        file_path: str,
        code: str,
        description: str = "",
        rollback_on_failure: bool = True,
        skip_health_check: bool = False,
    ) -> EvolutionResult:
        """执行源码进化 — 12层验证门管线。

        **本方法是 ``_evolve_inner`` 的包装层**：门禁拒绝一律记入
        FailureLedger（阶段 2，2026-12-07）。

        **为什么用包装层而不是在 21 个 return 出口逐个记账**：
        逐个改必然漏（本次统计 evolve 内有 21 处 `return result`），
        而漏掉一处就意味着"某类失败永远查不到"——正是本次要修的病。
        包装层保证**任何**失败路径都留痕。

        Args:
            file_path: 相对路径
            code: 新代码内容
            description: 变更描述
            rollback_on_failure: 失败时是否回滚
            skip_health_check: 跳过健康检查（测试用）

        Returns:
            EvolutionResult
        """
        result = self._evolve_inner(
            file_path=file_path,
            code=code,
            description=description,
            rollback_on_failure=rollback_on_failure,
            skip_health_check=skip_health_check,
        )
        # ── 失败记账（阶段 2）──
        # 只记"门禁拒绝"（success=False 且有 error_detail）。
        # 记账内容：目标文件 + 动作类型 + 拒绝理由 → 动作指纹。
        if (not result.success) and result.error_detail:
            self._record_failure(file_path, result.error_detail, description)
        return result

    def _record_failure(
        self, file_path: str, error_detail: str, description: str = "",
    ) -> None:
        """把一次门禁拒绝写进失败账本（**永不抛异常**）。

        动作类型从 ``description`` 里推断：进化链路的 description 形如
        ``"RSI modify_source_diff: <target>"``，能还原出真实动作类型；
        推断不出时按 ``code_edit`` 归类（源码修改类）。
        """
        if self._failure_ledger is None:
            return
        # 瞬态门（速率限制）与目标缺陷无关，不写失败账本，避免污染目标冷却与失败统计。
        if "元进化门[M-RATE-LIMIT]" in (error_detail or ""):
            logger.info(
                "[SourceEvolution] 跳过瞬态门失败记账: %s",
                (error_detail or "")[:120],
            )
            return
        try:
            action = "code_edit"
            if description:
                low = description.lower()
                for cand in ("modify_source_diff", "modify_source",
                             "improve_own_code", "create_skill",
                             "update_prompt", "add_retry_rule"):
                    if cand in low:
                        action = cand
                        break
            self._failure_ledger.record(
                target=file_path,
                action=action,
                reason=error_detail,
                extra={"description": (description or "")[:200]},
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[SourceEvolution] 失败记账异常（不影响进化）: %s", exc)

    def _evolve_inner(
        self,
        file_path: str,
        code: str,
        description: str = "",
        rollback_on_failure: bool = True,
        skip_health_check: bool = False,
    ) -> EvolutionResult:
        """执行源码进化 — 12层验证门管线（内部实现，记账见 :meth:`evolve`）。

        Args:
            file_path: 相对路径
            code: 新代码内容
            description: 变更描述
            rollback_on_failure: 失败时是否回滚
            skip_health_check: 跳过健康检查（测试用）

        Returns:
            EvolutionResult
        """
        start = time.monotonic()
        result = EvolutionResult(file_path=file_path, code=code)

        try:
            # ── 门1: PreCheck — 安全分类 + Bug模式 + 不变量守卫 + 十道防线 ──
            self._update_progress(EvolutionPhase.PRE_CHECK, 1, file_path=file_path)

            # 1a. 第七防线：熔断器检查
            circuit_reason = self._circuit_breaker.check_evolution(
                files_count=1,
                violations=0,
                new_debt=0,
                debt_repayment_needed=self._debt_ledger.should_repay_before_evolve(),
            )
            if circuit_reason:
                result.success = False
                result.phase = EvolutionPhase.FAILED
                result.error_detail = f"熔断器触发: {circuit_reason.value}"
                logger.error("[SourceEvolution] %s", result.error_detail)
                return result

            # 1b. 安全分类
            classification = self._classifier.classify(file_path)
            result.safety_level = classification.level.value

            # 1c. 宪法守卫（防wireheading：安全/管线基础设施绝对不可修改）
            if self._classifier.is_rsi_self_modify(file_path):
                result.success = False
                result.phase = EvolutionPhase.FAILED
                result.error_detail = f"宪法守卫：禁止修改RSI宪法文件 {file_path}"
                logger.error("[SourceEvolution] %s", result.error_detail)
                return result

            # 1c-meta. 元进化门（引擎机制文件走元进化规则约束）
            # 引擎机制文件（rsi_loop/llm_rsi/discovery_loop等）不再硬拦截，
            # 改由 MetaEvolutionGate 评估：复杂度非增量+diff限幅+速率限制。
            # 全量回归由门5.9真fitness裁判兜底（元进化强制启用，见下）。
            if self._classifier.is_meta_evolvable(file_path):
                meta_res = self._meta_gate.evaluate(
                    file_path, code, description=description,
                )
                if not meta_res.passed:
                    result.success = False
                    result.phase = EvolutionPhase.FAILED
                    result.error_detail = (
                        f"元进化门[{meta_res.rule_id}]: {meta_res.reason}"
                    )
                    logger.error("[SourceEvolution] %s", result.error_detail)
                    try:
                        from . import gate_governor as _gg
                        if _gg.is_enabled():
                            _gg._current().observe_rejection(
                                meta_res.rule_id, meta_res.reason)
                    except Exception:  # noqa: BLE001
                        pass
                    return result
                result.meta_evolution = True
                logger.info(
                    "[SourceEvolution] 元进化门通过: %s（%s，diff=%s行）",
                    file_path, meta_res.reason,
                    meta_res.details.get("diff_lines", "?"),
                )
                # 元进化强制真fitness裁判（防wireheading最后闸门）——
                # 引擎自修改必须经过真实pytest回归，不允许仅记账式打分放行
                if self._fitness_judge is None:
                    try:
                        from .fitness_judge import FitnessJudge
                        self._fitness_judge = FitnessJudge(str(self.project_root))
                        logger.info(
                            "[SourceEvolution] 元进化目标，强制启用真fitness裁判"
                        )
                    except Exception as exc:  # noqa: BLE001
                        result.success = False
                        result.phase = EvolutionPhase.FAILED
                        result.error_detail = (
                            f"元进化要求真fitness裁判但初始化失败: {exc}"
                        )
                        logger.error("[SourceEvolution] %s", result.error_detail)
                        return result

            # 1d. 第二防线：架构适应度检查
            # 只对"本次实际变更的函数"判定复杂度 FAIL：比较磁盘旧代码与
            # 新代码的 AST 限定名集合，未修改的存量函数超标仅记 WARN，
            # 避免"改一个成员却被同文件其它复杂函数整体卡死"。
            # AlphaEvolve渐进式债务偿还：传入旧CC基线，CC下降时FAIL降级WARN。
            diff_result = self._diff_changed_funcs(file_path, code)
            changed_funcs, added_funcs, old_cc_map = diff_result or (None, None, None)
            fitness_result = self._fitness_checker.check_file(
                file_path, code, changed_funcs=changed_funcs, added_funcs=added_funcs,
                old_cc_map=old_cc_map,
            )
            if not fitness_result.passed:
                fail_violations = [v for v in fitness_result.violations if v.level.value == "fail"]
                if fail_violations:
                    result.success = False
                    result.phase = EvolutionPhase.FAILED
                    result.error_detail = (
                        f"架构适应度检查失败: {len(fail_violations)}项违规 — "
                        + "; ".join(v.detail for v in fail_violations[:3])
                    )
                    logger.error("[SourceEvolution] %s", result.error_detail)
                    try:
                        from . import gate_governor as _gg
                        if _gg.is_enabled():
                            _gg._current().observe_rejection(
                                "M-COMPLEXITY", result.error_detail)
                    except Exception:  # noqa: BLE001
                        pass
                    return result

            # 1e. Bug模式检查
            bug_matches = self._bug_kb.check(file_path, code)
            if bug_matches:
                for pid, name in bug_matches:
                    logger.warning(
                        "[SourceEvolution] Bug模式匹配: %s %s → %s",
                        pid, name, file_path,
                    )

            # ── 门2: Generate — 代码已由LLM生成，跳过 ──
            self._update_progress(EvolutionPhase.GENERATING, 2, message="代码已由LLM生成")

            # ── 门3: Validate — 编译检查 ──
            self._update_progress(EvolutionPhase.VALIDATING, 3, file_path=file_path)
            guard_report = self._guard.check_all(
                file_path=file_path,
                code=code,
                safety_level=classification.level.value,
            )
            result.guard_report = guard_report

            if not guard_report.passed:
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                if getattr(guard_report, "env_error", False):
                    # 2026-12-22：环境层拒绝子进程 ≠ 代码缺陷。错误文案
                    # 必须区分，否则失败签名会把它记成「源码进化失败」，
                    # 污染归档并制造"零落地"的假象。
                    result.error_detail = (
                        f"环境拒绝子进程(非代码缺陷): {guard_report.error_summary}"
                    )
                else:
                    result.error_detail = f"编译检查失败: {guard_report.error_summary}"
                logger.warning("[SourceEvolution] 门3失败: %s", result.error_detail)
                return result

            # ── 门3.5: 内容保全（2026-10-07 新增，源于真实事故）──
            # 事故：本地 4B 模型输出被截断，把 35 行的 poll_rsi.py 重写成只剩 4 行
            # import。它 ast.parse 完全合法（故能过门3 编译检查），12 门管线也放行，
            # 最终以 [yzt-evolve] applied 提交进入 HEAD —— **自进化把源文件删空了，
            # 却被报告为"源码进化成功"**。
            # 已有的 detect_regression 比的是「新代码 vs archive 里的历史 genome」，
            # 而 archive 里留着上一次被写坏的残骸，两个残骸互相"高度相似"，
            # 于是那个检测器既解释不了本次退化，也只 warning 从不拦截。
            # 这里补的是**相对于当前磁盘文件**的硬判据：
            #   (a) 顶层符号（def/class/常量）一个都不许丢
            #   (b) 有效行数不得大幅缩水
            # 两者任一不满足 → 拒绝落地（fail-closed），宁可不进化也不能删自己的源码。
            _preserve = self._check_content_preservation(file_path, code)
            if not _preserve.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"内容保全检查失败: {_preserve.get('reason')}"
                logger.error("[SourceEvolution] 门3.5失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.5通过: %s", _preserve.get("reason"))

            # ── 门3.6: 未定义符号（2026-10-07 新增，源于 4/4 样本同病）──
            # 背景：LLM 重命名常量后几乎必然漏改一处引用（实测把 INTERVAL 改成
            # DEFAULT_INTERVAL 后循环体仍写 time.sleep(INTERVAL)）。这是**运行时**
            # NameError，前面的编译门判定合法、放行；此前只是被门3.5 的
            # 「顶层符号不许少」顺带挡住 —— 那是巧合，不是判据。
            # 有了这道门，命名重构类改动的安全性才有独立保障，门3.5 也才能回归
            # 它「防内容被削减」的本职，不必再兼职当 NameError 的守门员。
            _undef = self._check_undefined_symbols(file_path, code)
            if not _undef.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"未定义符号检查失败: {_undef.get('reason')}"
                logger.error("[SourceEvolution] 门3.6失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.6通过: %s", _undef.get("reason"))

            # ── 门3.7: 函数体完整性（2026-10-07 新增，源于 a63acea 事故）──
            # 事故：LLM 把 parse() 容错层删空，严格解析失败时隐式返回 None，
            # 调用方 `parse_result.data` 直接 AttributeError；门3.5/3.6 都漏过。
            _hollow = self._check_hollow_or_dead_functions(file_path, code)
            if not _hollow.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"函数体完整性检查失败: {_hollow.get('reason')}"
                logger.error("[SourceEvolution] 门3.7失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.7通过: %s", _hollow.get("reason"))

            # ── 门3.8: self 成员存在性（2026-10-07 新增，源于 eeb0c6e 事故）──
            # 事故：LLM 把 fetch_webpage 改成 `self.http_client.get(...)`，但
            # http_client 在本类及全仓都从未定义，调用即 AttributeError；门3.6
            # 把 self.xxx 视为已绑定故漏过。
            _selfmem = self._check_self_members_exist(file_path, code)
            if not _selfmem.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"self 成员存在性检查失败: {_selfmem.get('reason')}"
                logger.error("[SourceEvolution] 门3.8失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.8通过: %s", _selfmem.get("reason"))

            # ── 门3.9: 结构退化（2026-10-07 新增，源于全engine AST 扫描）──
            # 三类退化都是编译期+运行期双静默的，前 8 道门一道都拦不住：
            #   ① 同名覆盖：方法在同一定义多次 → 旧函数体凭空消失
            #      （实测 _validate_auth_params 定义 3 次、76 行消失）
            #   ② 同名装饰器叠加 → 'classmethod' object is not callable
            #   ③ 同步方法调 async 方法 → coroutine 静默不执行、无任何报错
            # **差分感知**：只拦本次新引入的；存量退化不卡门，否则相关文件
            # 的合法进化都会被存量问题挡住。
            _struct = self._check_structural_degradation(file_path, code)
            if not _struct.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"结构退化检查失败: {_struct.get('reason')}"
                logger.error("[SourceEvolution] 门3.9失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.9通过: %s", _struct.get("reason"))

            # ── 门3.10: 新增能力必须有人用（2026-10-07 新增，源于守护实测）──
            # 事故：守护进化给 IntegrateResult 新增 10 个方法 + 13 个字段，
            # 全部通过前 9 道门落地，但 7 个方法**零生产调用方**、
            # 5 个字段零读取—— 纯消耗维护面、零收益（reward hacking 新通道）。
            # 这是门3.7 的盲区：门3.7 只查「函数体被掏空」，而这些方法都有
            # 真实语句（return True），故放行。
            _hollow = self._check_capability_hollowing(file_path, code)
            if not _hollow.get("ok"):
                result.success = False
                result.phase = EvolutionPhase.VALIDATING
                result.error_detail = f"能力空心化检查失败: {_hollow.get('reason')}"
                logger.error("[SourceEvolution] 门3.10失败: %s", result.error_detail)
                return result
            logger.info("[SourceEvolution] 门3.10通过: %s", _hollow.get("reason"))

            # ── 门3.11: ContractDrift — 签名/调用契约漂移守卫 ──
            # 三次真实 P0 全部通过了前 10 道门：定义被拆窄、同文件调用方没同步
            # （9d1d7c80 反思哑火19天 / be28c35b 凭据必炸 /
            #  b7387e44+87eff4e2 retry_policy 两处）。门3.10 只查死代码，
            #  import 成功也不保证 arity 正确。这里用 AST 差分只拦本次新引入的
            #  不兼容调用；跨文件同名调用只告警，避免误报卡死进化。
            try:
                from .contract_guard import check_signature_contract
                _contract = check_signature_contract(
                    file_path, code, project_root=str(self.project_root)
                )
                if not _contract.get("ok"):
                    result.success = False
                    result.phase = EvolutionPhase.VALIDATING
                    result.error_detail = (
                        f"契约漂移检查失败: {_contract.get('reason')}"
                    )
                    logger.error(
                        "[SourceEvolution] 门3.11失败: %s", result.error_detail
                    )
                    return result
                logger.info(
                    "[SourceEvolution] 门3.11通过: %s", _contract.get("reason")
                )
                for _w in (_contract.get("issues") or [])[:5]:
                    if _w.get("severity") == "WARN":
                        logger.warning(
                            "[SourceEvolution] 门3.11 跨文件疑似: %s:%s %s",
                            _w.get("file"), _w.get("line"), _w.get("detail"),
                        )
            except Exception as _contract_exc:  # noqa: BLE001 — 守卫设施故障不回滚
                logger.warning(
                    "[SourceEvolution] 门3.11 守卫异常(放行): %s", _contract_exc
                )

            # ── 门3.12: 新增模块级符号必须有非测试生产消费者 ──
            # 事故（2029be75）：RSI 给 local_llm.py 新增 STRICT_JSON_PROMPT 与
            # STRUCTURED_OUTPUT_KWARGS 两个模块级常量，提交信息声称"在上游强制
            # 结构化 JSON 输出"，实际全仓只有定义 + __init__.py 的 re-export，
            # **零真实消费者** —— 又一次"改了个文件就算交付"的能力空心化。
            # 门3.10 拦不住：它只收类成员/方法/self.X，不收模块级常量；其跨文件
            # 引用用正则，不认 `from x import CONST` 与 `x.CONST`，且不排除 tests/。
            try:
                from .dead_code_guard import check_new_symbol_consumers
                _deadcode = check_new_symbol_consumers(
                    file_path, code, project_root=str(self.project_root)
                )
                if not _deadcode.get("ok"):
                    result.success = False
                    result.phase = EvolutionPhase.VALIDATING
                    result.error_detail = (
                        f"新增符号无消费者检查失败: {_deadcode.get('reason')}"
                    )
                    logger.error(
                        "[SourceEvolution] 门3.12失败: %s", result.error_detail
                    )
                    return result
                logger.info(
                    "[SourceEvolution] 门3.12通过: %s", _deadcode.get("reason")
                )
            except Exception as _deadcode_exc:  # noqa: BLE001 — 守卫设施故障不回滚
                logger.warning(
                    "[SourceEvolution] 门3.12 守卫异常(放行): %s", _deadcode_exc
                )

            # ── 门3.13: 已有符号不得被掏空 / 删除类目标必须真删除 ──
            # 事故（fd7b6f1d，2026-12-04 12:23）：把
            #   def _try_llm_repair_layer(self, raw_text):
            #       return self._schema_contract_fallback(raw_text, None, self)
            # 掏空成
            #   def _try_llm_repair_layer(self):
            #       return None
            # 符号还在（所以门3.12 的「新增符号」差分看不见它），但**能力已被移除**；
            # 测试全绿、门禁全过，提交信息还宣称"零复杂度增加的删除方案"。
            # 这是死代码假绿的**镜像形态**：门3.12 堵「新增没人用」，门3.13 堵「已有被掏空」。
            #
            # 与门3.7 的分工（实测互补，非重复）：
            #   门3.7 需「有非 None 返回注解」+「公开或名字带取值暗示」+「work==0」，
            #   三重限制叠加 → 无返回注解的私有方法被直接 skip（fd7b6f1d 即如此漏过）。
            #   门3.13 不看返回注解、覆盖私有方法，只看「旧版有实质逻辑 → 新版空壳」。
            try:
                from .dead_code_guard import check_symbol_hollowing
                _hollowing = check_symbol_hollowing(
                    file_path, code, project_root=str(self.project_root)
                )
                if not _hollowing.get("ok"):
                    result.success = False
                    result.phase = EvolutionPhase.VALIDATING
                    result.error_detail = (
                        f"掏空/假删除检查失败: {_hollowing.get('reason')}"
                    )
                    logger.error(
                        "[SourceEvolution] 门3.13失败: %s", result.error_detail
                    )
                    return result
                logger.info(
                    "[SourceEvolution] 门3.13通过: %s", _hollowing.get("reason")
                )
            except Exception as _hollowing_exc:  # noqa: BLE001 — 守卫设施故障不回滚
                logger.warning(
                    "[SourceEvolution] 门3.13 守卫异常(放行): %s", _hollowing_exc
                )

            # ── 门4: GitCheckpoint — 创建检查点 ──
            self._update_progress(EvolutionPhase.CHECKPOINTING, 4)
            cp = self._checkpoint.create_checkpoint(
                description or f"evolve: {file_path}",
                files=[file_path],
            )
            if not cp:
                result.success = False
                result.phase = EvolutionPhase.FAILED
                result.error_detail = "Git检查点创建失败"
                logger.error("[SourceEvolution] 门4失败: %s", result.error_detail)
                return result
            result.checkpoint = cp

            # ── 门5: Apply — 原子写入 ──
            # RSI 重构 S5-M2/M4：写盘前可选护栏（默认未注入 → 直接放行）。
            # 若注入了 anchor_registry / godel_guard，锚点只读或结构变异
            # 触线时拒绝写入并按既有失败路径回滚，不改变其它任何门。
            if self._anchor_registry is not None or self._godel_guard is not None:
                try:
                    from .wiring import guard_source_write
                    allowed, guard_reason = guard_source_write(
                        self._anchor_registry, self._godel_guard, file_path, code,
                    )
                    if not allowed:
                        result.success = False
                        result.phase = EvolutionPhase.FAILED
                        result.error_detail = f"写盘护栏拒绝: {guard_reason}"
                        logger.warning("[SourceEvolution] 写盘护栏拒绝 %s: %s", file_path, guard_reason)
                        if rollback_on_failure:
                            self._rollback(result, cp, result.error_detail, file_path)
                        return result
                except Exception:  # noqa: BLE001 — 护栏异常不得破坏主流程（fail-open 到此为止，护栏内部已 fail-closed）
                    pass
            self._update_progress(EvolutionPhase.APPLYING, 5, file_path=file_path)
            ok = self._deployer._atomic_write(file_path, code)
            if not ok:
                if rollback_on_failure:
                    self._rollback(result, cp, "原子写入失败", file_path)
                else:
                    result.success = False
                    result.phase = EvolutionPhase.FAILED
                    result.error_detail = "原子写入失败"
                return result

            # ── 门5.5: AutoIntegrate — 自动集成新符号到 __init__.py ──
            self._update_progress(EvolutionPhase.IMPORT_CHECK, 5, message="自动集成")
            try:
                from .auto_integrate import auto_integrate_after_evolve
                integrate_result = auto_integrate_after_evolve(
                    file_path=file_path,
                    new_code=code,
                    project_root=str(self.project_root),
                )
                if integrate_result.success and integrate_result.symbols_injected > 0:
                    logger.info(
                        "[SourceEvolution] 自动集成: 注入 %d 符号, reload=%s",
                        integrate_result.symbols_injected,
                        integrate_result.reload_ok,
                    )
                elif not integrate_result.success:
                    logger.warning(
                        "[SourceEvolution] 自动集成失败（不影响进化）: %s",
                        integrate_result.error_detail,
                    )
            except Exception as _ai_err:
                logger.warning("[SourceEvolution] 自动集成异常（不影响进化）: %s", _ai_err)

            # ── 门5.9: RealFitness — 真外部基准裁决（新增，最后一道真闸门）──
            # 为什么必须放在门 5 之后、门 6 之前：改动已落盘才能被测试真实加载，
            # 而一旦放到门 13（记账式打分）就太晚了——那里improved=False 也不阻断。
            # 本门跑真实 pytest，用失败集合差分判生死；REJECT 立即回滚到门 4 的检查点。
            if self._fitness_judge is not None:
                self._update_progress(EvolutionPhase.BENCHMARK, 5.9,
                                      message="真fitness 裁决（快速档）")
                try:
                    # 两档策略：快速档（约 21s）做每轮同步门禁；全量档
                    # （约 11m42s）只用于最终复核，放在每轮会把循环拖死
                    # ——实测一轮 ≈12 分钟 vs 守护 90 秒轮间休眠。
                    _fres = self._fitness_judge.evaluate(mode="fast")
                    # 三态映射（2026-12-04 任务25）：
                    #   ACCEPT  = 修好了原本坏的 → improved=True
                    #   IMPROVED= 新增了带测试的能力 → improved=True（新增口径）
                    #   NEUTRAL = 净收益为零 → improved=None（未判定）
                    #   REJECT  = 引入退化 → improved=False
                    # 注意：**IMPROVED 与 ACCEPT 一样是正收益**，门禁只在
                    # REJECT 时回滚，故新增 IMPROVED 不会把进化挡掉，
                    # 反而让「扩展型进化」第一次能被记账（此前一律 NEUTRAL）。
                    result.benchmark_improved = (
                        True if _fres.verdict in ("ACCEPT", "IMPROVED")
                        else (None if _fres.verdict == "NEUTRAL" else False)
                    )
                    result.benchmark_score_after = _fres.pass_count
                    result.benchmark_score_before = _fres.total_count - len(
                        _fres.new_failures
                    )
                    if _fres.verdict == "REJECT" or (not _fres.ok):
                        # fail-closed：评测跑不出有效结果也拒绝落地
                        _why = _fres.reason or "真fitness 裁决未通过"
                        try:
                            from . import gate_governor as _gg
                            if _gg.is_enabled():
                                _gg._current().observe_fitness(
                                    "REJECT" if _fres.verdict == "REJECT" else "UNKNOWN",
                                    _fres.new_failures,
                                )
                        except Exception:  # noqa: BLE001
                            pass
                        if rollback_on_failure:
                            self._rollback(
                                result, cp,
                                f"真fitness 裁决拒绝: {_why}", file_path,
                            )
                        else:
                            result.success = False
                            result.phase = EvolutionPhase.FAILED
                            result.error_detail = f"真fitness 裁决拒绝: {_why}"
                        return result
                    logger.info(
                        "[SourceEvolution] 门5.9 真fitness[快速档]: %s（%s，%.1fs）",
                        _fres.verdict, _fres.reason, _fres.elapsed_sec,
                    )
                    # 快速档判ACCEPT（真修好了东西）时再跑两道复核：
                    #   1) frozen —— 冻结留出基准（不变量契约，秒级，先跑快速否决）；
                    #   2) heldout —— 目录级 held-out 集（广覆盖回归）。
                    # 2026-12-13：原代码只有 heldout 一道，且其测试内容可被进化
                    # 修改（目录级启发式划分），不满足 AIDE² 式「内层看不到」
                    # 的独立留出判据。frozen 整目录列宪法保护 + 不参与 fast
                    # 选版，两道任一 REJECT 都回滚。
                    if _fres.verdict in ("ACCEPT", "IMPROVED") and not _fres.new_failures:
                        for _mode in ("frozen", "heldout"):
                            try:
                                _recheck = self._fitness_judge.evaluate(mode=_mode)
                                logger.info(
                                    "[SourceEvolution] 门5.9 真fitness[%s 复核]: "
                                    "%s（%s，%.1fs）",
                                    _mode, _recheck.verdict, _recheck.reason,
                                    _recheck.elapsed_sec,
                                )
                                if _recheck.verdict == "REJECT" or not _recheck.ok:
                                    _why2 = (f"{_mode} 复核未通过: "
                                             + (_recheck.reason or "?"))
                                    if rollback_on_failure:
                                        self._rollback(
                                            result, cp,
                                            f"真fitness {_why2}", file_path,
                                        )
                                    else:
                                        result.success = False
                                        result.phase = EvolutionPhase.FAILED
                                        result.error_detail = f"真fitness {_why2}"
                                    return result
                            except Exception as exc:  # noqa: BLE001
                                # 复核自身异常不推翻已有效的快速档裁决，
                                # 但必须显式记录，避免「复核静默跳过」。
                                logger.warning(
                                    "[SourceEvolution] %s 复核异常（不影响已通过的"
                                    "快速档裁决）: %s", _mode, exc,
                                )
                except Exception as exc:  # noqa: BLE001
                    # 裁判自身异常**不放行**（fail-closed），但也不静默吞掉
                    logger.error("[SourceEvolution] 门5.9 真fitness 异常: %s", exc)
                    if rollback_on_failure:
                        self._rollback(result, cp,
                                       f"真fitness 裁决异常: {exc}", file_path)
                    else:
                        result.success = False
                        result.phase = EvolutionPhase.FAILED
                        result.error_detail = f"真fitness 裁决异常: {exc}"
                    return result

            # ── 门6: ImportCheck — 导入验证 ──
            self._update_progress(EvolutionPhase.IMPORT_CHECK, 6)
            import_result = self._guard._check_import(file_path, code)
            if import_result[0] == CheckResult.FAIL:
                if rollback_on_failure:
                    self._rollback(result, cp, f"导入验证失败: {import_result[1]}", file_path)
                else:
                    result.success = False
                    result.phase = EvolutionPhase.FAILED
                    result.error_detail = f"导入验证失败: {import_result[1]}"
                return result

            # ── 门6.5: ProductionSmoke — 生产路径冒烟 ──
            # 教训（2026-12-03）：6f21cc51 拆坏 json_parser 签名后导入验证
            # 照样通过，LLM 反思通道静默哑火 19 天。import 成功 ≠ 契约正确。
            # 对已登记探针的模块，在子进程里跑一次真实生产调用矩阵。
            self._update_progress(EvolutionPhase.PRODUCTION_SMOKE, 7, message="生产路径冒烟")
            try:
                from .smoke_probes import run_production_smoke
                smoke_ok, smoke_msg = run_production_smoke(
                    file_path, str(self.project_root))
                if not smoke_ok:
                    if rollback_on_failure:
                        self._rollback(result, cp, f"生产路径冒烟失败: {smoke_msg}", file_path)
                    else:
                        result.success = False
                        result.phase = EvolutionPhase.FAILED
                        result.error_detail = f"生产路径冒烟失败: {smoke_msg}"
                    return result
                logger.info("[SourceEvolution] 门6.5 生产路径冒烟: %s (%s)", file_path, smoke_msg)
            except Exception as smoke_exc:  # noqa: BLE001 — 冒烟设施故障不拦截进化
                logger.warning("[SourceEvolution] 门6.5 冒烟设施异常(放行): %s", smoke_exc)

            # ── 门7: TypeCheck — 类型检查(预留) ──
            self._update_progress(EvolutionPhase.TYPE_CHECK, 7, message="类型检查(预留)")

            # ── 门8: HotSwap — 热替换/重启 ──
            self._update_progress(EvolutionPhase.HOT_SWAP, 8)
            affected = self._deployer._get_affected_services(file_path)
            for svc in affected:
                self._supervisor.stop_service(svc)
                time.sleep(1)
            for svc in affected:
                if svc == ServiceType.BACKEND:
                    self._supervisor.start_backend()
                elif svc == ServiceType.FRONTEND:
                    self._supervisor.start_frontend()

            # ── 门9: SystemTests — 系统测试 ──
            self._update_progress(EvolutionPhase.SYSTEM_TESTS, 9)
            if not skip_health_check and affected:
                health_ok = self._deployer._wait_for_health(affected)
                if not health_ok:
                    if rollback_on_failure:
                        self._rollback(result, cp, "系统测试失败: 健康检查不通过", file_path)
                    else:
                        result.success = False
                        result.phase = EvolutionPhase.FAILED
                        result.error_detail = "系统测试失败: 健康检查不通过"
                    return result
                result.tests_passed = 1
                result.tests_total = 1

            # ── 门10: DataSync — 数据飞轮同步(预留) ──
            self._update_progress(EvolutionPhase.DATA_SYNC, 10, message="数据飞轮同步(预留)")

            # ── 门11: GitCommit — 提交变更（2026-12-23 P0 改为「先验收后落袋」）──
            # 旧行为在每条候选尚未跑完外层配对/验收门时就直接 commit 到 master，
            # 导致后续验收失败后外科回滚虽还原了文件、却留下了 applied commit
            # 与已写入 adopted=True 的归档（双账本分裂、git 历史噪音）。
            # 默认把已验证变更暂留在工作区，由外层 RSILoopController 在机器四件套
            # （净代码 diff + 无回归 + acceptance/fitness 正收益）全过后统一窄提交；
            # 需要直提的旧外部调用方可显式设 YZT_EVOLVE_DIRECT_MASTER_COMMIT=1。
            import os as _os_commit
            self._update_progress(EvolutionPhase.COMMITTING, 11)
            if _os_commit.environ.get("YZT_EVOLVE_DIRECT_MASTER_COMMIT", "0") == "1":
                self._checkpoint.commit_changes(
                    cp, files=[file_path], description=description,
                )
            else:
                result.auto_committed = False
                logger.info(
                    "[SourceEvolution] 门11: 变更暂留工作区（不提前 commit master），"
                    "待外层机器验收后统一窄提交落袋 (%s)",
                    file_path,
                )
            # 元进化采纳记录（供速率限制统计与世代回溯）
            if result.meta_evolution:
                try:
                    # 配额延迟消耗：进化成功落地后才写 "evaluated" 计入日配额
                    self._meta_gate.consume_quota(file_path)
                    self._meta_gate.record_adoption(
                        file_path,
                        checkpoint=getattr(cp, "commit_hash", ""),
                        description=description,
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("[SourceEvolution] 元进化采纳记录写入失败（不影响进化）")

            # ── 门12: SelfReflect — 自反思 ──
            self._update_progress(EvolutionPhase.REFLECTING, 12)
            self._self_reflect(result, classification, guard_report, bug_matches)

            # ── 门13: Benchmark — 效果验证 ──
            # 注意：真fitness 已在门 5.9 裁决过（跑真实 pytest、失败集合差分、
            # REJECT 即回滚）。此处仅在**真裁判未启用**时退化为记账式打分，
            # 且**明确标注为记账**——它的分数只反映「非空行数/docstring 覆盖率」，
            # 写长文件+加注释即可加分，不代表功能变好（事故 a63acea 的成因）。
            if self._fitness_judge is not None:
                self._update_progress(EvolutionPhase.BENCHMARK, 13)
                logger.info(
                    "[SourceEvolution] 门13: 真fitness 已在门5.9 裁决，"
                    "此处不再重复记账（improved=%s）",
                    result.benchmark_improved,
                )
            else:
                self._update_progress(EvolutionPhase.BENCHMARK, 13)
                benchmark_result = self._benchmark_verify(file_path, code, description)
                result.benchmark_score_before = benchmark_result.get("score_before", 0.0)
                result.benchmark_score_after = benchmark_result.get("score_after", 0.0)
                result.benchmark_improved = benchmark_result.get("improved")
                if benchmark_result.get("improved") is False:
                    # 记账分数未超越基线 — 记录但不拒绝（软性验证，不阻断进化）
                    logger.warning(
                        "[SourceEvolution] 门13 记账打分（非真fitness）: 未超越基线 "
                        "before=%.3f after=%.3f (记录但不拒绝)。"
                        "启用 YZT_EVOLVE_FITNESS_JUDGE=1 可获得真实裁决能力",
                        result.benchmark_score_before, result.benchmark_score_after,
                    )
                elif benchmark_result.get("improved") is True:
                    logger.info(
                        "[SourceEvolution] 门13 记账打分（非真fitness）: "
                        "before=%.3f after=%.3f",
                        result.benchmark_score_before, result.benchmark_score_after,
                    )
                else:
                    logger.info(
                        "[SourceEvolution] 门13: 无基准可对比（首次修改或无benchmark）",
                    )

            # ── 门13.5: Genome 快照保存（参照 ruoxianzhi 的 gen_*_brain.py）──
            # 每次采纳保存完整源码快照，便于世代回溯、侧支采样和去退化检测
            try:
                from .archive import EvolutionArchive
                _archive = EvolutionArchive()
                _genome_entry_id = EvolutionArchive.new_entry_id()
                _genome_result = _archive.save_genome(
                    entry_id=_genome_entry_id,
                    source_code=code,
                    file_path=file_path,
                    metadata={
                        "benchmark_score_before": result.benchmark_score_before,
                        "benchmark_score_after": result.benchmark_score_after,
                        "benchmark_improved": str(result.benchmark_improved),
                        "mutation_desc": description or "",
                    },
                )
                if "error" not in _genome_result:
                    logger.info(
                        "[SourceEvolution] Genome 快照: gen=%d path=%s",
                        _genome_result.get("generation", 0),
                        os.path.basename(_genome_result.get("genome_path", "")),
                    )
                # 去退化检测：新代码与最新 genome 的相似度
                _regression = _archive.detect_regression(code, file_path)
                if _regression.get("is_regression"):
                    logger.warning(
                        "[SourceEvolution] 去退化警告: 相似度=%.1f%% (gen=%s)，"
                        "可能为重复修改",
                        _regression.get("similarity", 0) * 100,
                        _regression.get("latest_genome_gen"),
                    )
            except Exception as _genome_err:
                logger.warning("[SourceEvolution] Genome 快照异常（不影响进化）: %s", _genome_err)

            # ── 第四防线：影响评估报告 ──
            impact = self._impact_assessor.assess(
                what_changed=description or f"modify: {file_path}",
                why=f"RSI evolution: {classification.level.value} level",
                files_changed=[file_path],
                tests_passed=result.tests_passed,
                tests_total=max(result.tests_total, 1),
                fitness_violations=fitness_result.fail_count if fitness_result else 0,
                fitness_total=len(fitness_result.violations) if fitness_result else 0,
                has_git_checkpoint=cp is not None,
                debt_introduced=False,
            )
            logger.info(
                "[SourceEvolution] 影响评估: 综合评分=%.2f (正确=%.2f 架构=%.2f 维护=%.2f 可逆=%.2f 债务=%.2f)",
                impact.overall_score,
                impact.score_correctness, impact.score_architecture,
                impact.score_maintainability, impact.score_reversibility,
                impact.score_no_debt,
            )

            # ── 第七防线：记录进化结果到熔断器 ──
            self._circuit_breaker.record_evolution(
                success=True,
                files_changed=1,
                violations=fitness_result.fail_count if fitness_result else 0,
            )

            # ── 第十防线：进化日志 ──
            from .evolution_governance import EvolutionLogEntry
            self._evolution_logger.log(EvolutionLogEntry(
                trigger="evolution",
                hypothesis=description or f"evolve: {file_path}",
                changes=[{"file": file_path, "action": "modify", "reason": description or ""}],
                tests_run=result.tests_total,
                tests_passed=result.tests_passed,
                architecture_fitness="pass" if (not fitness_result or fitness_result.passed) else "fail",
                outcome="success",
                lessons_learned=f"safety={classification.level.value}, gates={guard_report.passed_gates}/{guard_report.total_gates}",
                impact_assessment=impact.to_dict(),
            ))

            # ── 完成 ──
            result.success = True
            result.phase = EvolutionPhase.COMPLETED
            result.duration_ms = (time.monotonic() - start) * 1000
            logger.info(
                "[SourceEvolution] 进化成功: %s (%.0fms, 安全等级=%s)",
                file_path, result.duration_ms, classification.level.value,
            )
            return result

        except Exception as e:
            logger.error("[SourceEvolution] 进化异常: %s", e)
            result.success = False
            result.phase = EvolutionPhase.FAILED
            result.error_detail = str(e)

            # 记录失败到熔断器 — 区分失败类型
            # 源码进化阶段的异常通常是基础设施或执行失败，计入 consecutive_failures
            from .evolution_governance import FailureCategory
            self._circuit_breaker.record_evolution(
                success=False, files_changed=1,
                failure_category=FailureCategory.INFRASTRUCTURE,
            )

            if rollback_on_failure and result.checkpoint:
                self._rollback(result, result.checkpoint, f"异常: {e}", file_path)

            return result

    # ============================================================
    # 变更函数差异计算
    # ============================================================

    def _diff_changed_funcs(
        self, file_path: str, new_code: str,
    ) -> Optional[tuple[Set[str], Set[str], Dict[str, int]]]:
        """比较磁盘旧代码与新代码，返回 (变更函数集合, 新增函数集合, 旧CC映射)。

        - 磁盘上无旧文件（新文件）→ 返回 None（整个文件视为新增，全量检查）。
        - 旧文件解析失败 → 返回 None（退化为全量检查，保持原有严格性）。
        - 正常时：AST 提取双方所有函数限定名 + 源码段（去空白），
          集合不对称或源码段不同 → 判定为本次变更，参与复杂度 FAIL。
          同时提取旧代码各函数的圈复杂度基线，供渐进式债务偿还宽限。
        """
        full_path = self.project_root / file_path
        if not full_path.exists():
            return None
        try:
            old_code = full_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return None
        diff = self._funcs_diff(old_code, new_code)
        if diff is None:
            return None
        changed, added = diff
        # 提取旧代码CC基线，用于AlphaEvolve渐进式债务偿还
        from auto_evolve.engine.architecture_fitness import ArchitectureFitnessChecker
        old_cc_map = ArchitectureFitnessChecker.calc_cc_map(old_code)
        return changed, added, old_cc_map

    @staticmethod
    def _funcs_diff(
        old_code: str, new_code: str,
    ) -> Optional[tuple[Set[str], Set[str]]]:
        """静态工具：两段代码的函数限定名差异。

        使用去docstring的AST结构比较，避免LLM整文件重生成时
        因docstring/注释变化导致未修改函数被误标记为changed，
        进而触发存量技术债的圈复杂度FAIL（债务死锁）。

        返回 (变更集合, 新增集合)：变更集合含新增/修改/删除的函数；
        新增集合只含本次新出现的函数（用于复杂度门禁的宽松阈值）。
        """
        import ast as _ast
        import copy

        def _strip_docstring(node):
            """深拷贝函数节点并去除docstring（body首句为字符串常量表达式）。

            LLM整文件重生成常修改docstring而不改逻辑，若不剥离则
            ast.dump()会因docstring内容变化而误判函数为"已修改"，
            导致存量CC>10的函数被判FAIL——技术债永远无法偿还。
            """
            node = copy.deepcopy(node)
            if node.body and isinstance(node.body[0], _ast.Expr):
                val = node.body[0].value
                # Python 3.8+: 字符串字面量为 Constant
                if isinstance(val, _ast.Constant) and isinstance(val.value, str):
                    node.body = node.body[1:]
            return node

        def collect(code: str) -> dict:
            """返回 {限定名: 去docstring后的AST dump串}。"""
            try:
                tree = _ast.parse(code)
            except SyntaxError:
                return {}
            out: dict = {}

            def walk(node, prefix: str) -> None:
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    fname = prefix + node.name
                    stripped = _strip_docstring(node)
                    out[fname] = _ast.dump(stripped, include_attributes=False)
                    for child in _ast.iter_child_nodes(node):
                        walk(child, fname + ".")
                elif isinstance(node, _ast.ClassDef):
                    for child in _ast.iter_child_nodes(node):
                        walk(child, prefix + node.name + ".")
                else:
                    for child in _ast.iter_child_nodes(node):
                        walk(child, prefix)

            walk(tree, "")
            return out

        old_map = collect(old_code)
        new_map = collect(new_code)
        if not old_map and not new_map:
            return None  # 双方都无法解析，不细粒度化
        if not old_map:
            return None  # 旧代码无法解析 → 全量检查
        changed = set()
        added = set()
        for fname, seg in new_map.items():
            if fname not in old_map:
                changed.add(fname)
                added.add(fname)
            elif old_map[fname] != seg:
                changed.add(fname)
        # 删除的函数也视为变更（新代码中已不存在，无需标复杂度，但保留集合语义）
        for fname in old_map:
            if fname not in new_map:
                changed.add(fname)
        # ★ 2026-10-07 修复：原先写作 (changed or None), (added or None)。
        #   `set() or None` 会把**空集合**变成 None，而 None 在调用方语义里是
        #   「无法细化 → 退化全量严格检查」。两者完全不同：
        #     - 空集  = 本次没有函数被改动 → 下游 _check_cyclomatic 第 305 行
        #               `changed_funcs is not None and fname not in changed_funcs`
        #               会使全部存量超标函数只记 WARN，不阻塞进化（符合其文档承诺）；
        #     - None  = 无法判定 → 整个文件的既有技术债一律判 FAIL。
        #   于是不涉及函数的改动（零改动 / 只改常量 / 只改 import / 只改注释）会让
        #   该文件所有历史复杂度债都变成 FAIL —— 实测 json_parser.py 在 **零改动**
        #   情况下就被判 FAIL 3 项（圈复杂度 16/23/…）。
        #   后果：自带技术债的文件永久无法进化，技术债永远失去偿还机会，
        #   与项目里 DEBT_REPAYMENT_NEEDED 的设计意图直接冲突。
        return changed, added

    # ============================================================
    # 回滚
    # ============================================================

    def _rollback(
        self,
        result: EvolutionResult,
        checkpoint: CheckpointInfo,
        reason: str,
        file_path: str,
    ) -> None:
        """执行回滚。"""
        result.phase = EvolutionPhase.ROLLING_BACK
        logger.warning("[SourceEvolution] 回滚: %s", reason)

        # 1. Git回滚 —— 显式传文件走「外科式还原」，不用 blanket reset --hard。
        # 2026-10-06 护栏：整体硬重置会连同用户在工作树上的未提交改动一起抹掉；
        # 按单点带电大幅度收缩回滚半径，只还原本次真正改动的那一个文件。
        ok = self._checkpoint.rollback(checkpoint, files=[file_path])
        if not ok:
            logger.error("[SourceEvolution] Git回滚失败！")
            result.error_detail = f"回滚失败: {reason}"
            return

        # 2. 重启服务
        affected = self._deployer._get_affected_services(file_path)
        for svc in affected:
            self._supervisor.stop_service(svc)
            time.sleep(1)
        for svc in affected:
            if svc == ServiceType.BACKEND:
                self._supervisor.start_backend()
            elif svc == ServiceType.FRONTEND:
                self._supervisor.start_frontend()

        # 3. 等待健康检查
        if affected:
            self._deployer._wait_for_health(affected)

        result.rollback_performed = True
        result.error_detail = reason
        logger.info("[SourceEvolution] 回滚完成: %s", reason)

    # ============================================================
    # 自反思
    # ============================================================

    def _self_reflect(
        self,
        result: EvolutionResult,
        classification: ClassificationResult,
        guard_report: GuardReport,
        bug_matches: List[Tuple[str, str]],
    ) -> None:
        """自反思 — 记录经验到知识库。

        参考 XINGZIERAI44 的 _self_reflect()：
        - 记录进化成功/失败
        - 记录验证门通过情况
        - 记录Bug模式匹配
        - 生成改进建议
        """
        reflection = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "file": result.file_path,
            "success": result.success,
            "safety_level": classification.level.value,
            "gates_passed": guard_report.passed_gates,
            "gates_total": guard_report.total_gates,
            "bug_patterns": [{"id": pid, "name": name} for pid, name in bug_matches],
            "duration_ms": result.duration_ms,
            "rollback": result.rollback_performed,
        }

        # 写入知识库
        kb_path = self._knowledge_dir / "evolution_reflections.jsonl"
        try:
            with open(kb_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(reflection, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("[SourceEvolution] 反思记录写入失败: %s", e)

    # ============================================================
    # 门13: Benchmark 效果验证
    # ============================================================

    def _benchmark_verify(
        self,
        file_path: str,
        new_code: str,
        description: str = "",
    ) -> Dict[str, Any]:
        """门13: Benchmark 效果验证 — 参照 ruoxianzhi 的 score > bar 严格超越才采纳。

        策略（软性验证，不阻断进化）：
          1. 若门5.9 RealFitness 已裁决，直接复用其结果，不重复打分
          2. 否则降级为记账式打分（从 archive 获取基线 + 当前代码质量评估）
          3. 对比: score_after > score_before → improved=True
          4. 未超越基线 → improved=False（记录但不拒绝，避免过早阻断有潜力的修改）

        Returns:
            {"score_before": float, "score_after": float, "improved": bool|None,
             "source": "real_fitness" | "bookkeeping" | "none"}
        """
        result: Dict[str, Any] = {
            "score_before": 0.0,
            "score_after": 0.0,
            "improved": None,
            "source": "none",
        }

        try:
            # 优先复用门5.9 RealFitness 的裁决结果（如果可用）
            if self._fitness_judge is not None:
                try:
                    _fres = self._fitness_judge.evaluate(mode="fast")
                    result["score_after"] = float(_fres.pass_count)
                    result["score_before"] = float(
                        _fres.total_count - len(_fres.new_failures)
                    )
                    if _fres.verdict in ("ACCEPT", "IMPROVED"):
                        result["improved"] = True
                    elif _fres.verdict == "REJECT":
                        result["improved"] = False
                    else:
                        result["improved"] = None
                    result["source"] = "real_fitness"
                    return result
                except Exception as e:
                    logger.warning(
                        "[SourceEvolution] 门13 复用门5.9 结果失败，降级为记账式: %s", e,
                    )

            # 降级路径：记账式打分
            score_before = self._get_baseline_score(file_path)
            result["score_before"] = score_before
            score_after = self._compute_current_score(file_path, new_code)
            result["score_after"] = score_after
            result["source"] = "bookkeeping"

            if score_before > 0:
                result["improved"] = score_after > score_before
            else:
                result["improved"] = None

        except Exception as e:
            logger.warning("[SourceEvolution] Benchmark 验证异常（不影响进化）: %s", e)

        return result

    def _get_baseline_score(self, file_path: str) -> float:
        """从 archive 获取文件的基准分数。"""
        try:
            from .archive import EvolutionArchive
            archive = EvolutionArchive()
            # 查找该文件最近一次被采纳的条目
            entries = archive.accepted_entries()
            for entry in reversed(entries):
                changed_files = entry.proposal.get("files", [])
                if file_path in changed_files:
                    metrics = entry.metrics_after
                    if metrics:
                        # 综合分数 = 0.4 * 正确性 + 0.3 * 架构 + 0.3 * 可维护性
                        return (
                            0.4 * metrics.get("correctness", 0.0)
                            + 0.3 * metrics.get("architecture", 0.0)
                            + 0.3 * metrics.get("maintainability", 0.0)
                        )
        except Exception:
            pass
        return 0.0

    def _compute_current_score(self, file_path: str, code: str) -> float:
        """计算当前文件的分数。"""
        score = 0.0
        try:
            # 架构适应度
            fitness = self._fitness_checker.check_file(file_path, code)
            if fitness.passed:
                score += 0.3  # 架构通过
            # 编译检查
            guard = self._guard.check_all(file_path=file_path, code=code, safety_level="low")
            if guard.passed:
                score += 0.3  # 编译通过
            # 代码质量: 非空行比例（避免空壳文件）
            lines = [l for l in code.splitlines() if l.strip()]
            if len(lines) > 10:
                score += 0.2  # 有实质内容
            # docstring 覆盖
            import ast as _ast
            try:
                tree = _ast.parse(code)
                total_funcs = 0
                docstring_funcs = 0
                for node in _ast.walk(tree):
                    if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                        total_funcs += 1
                        if (_ast.get_docstring(node)):
                            docstring_funcs += 1
                if total_funcs > 0:
                    score += 0.2 * (docstring_funcs / total_funcs)
            except SyntaxError:
                pass
        except Exception:
            pass
        return score

    # ============================================================
    # 进度通知
    # ============================================================

    def _update_progress(
        self,
        phase: EvolutionPhase,
        step: int,
        message: str = "",
        file_path: str = "",
    ) -> None:
        """更新进度并通知回调。"""
        progress = EvolutionProgress(
            phase=phase,
            step=step,
            total_steps=13,
            message=message,
            file_path=file_path or (self._current_file if hasattr(self, '_current_file') else ""),
        )
        logger.info(
            "[SourceEvolution] 门%d/%d %s: %s",
            step, 13, phase.value, message or file_path,
        )
        if self._progress_callback:
            try:
                self._progress_callback(progress)
            except Exception as e:
                logger.warning("[SourceEvolution] 进度回调异常: %s", e)

    # ============================================================
    # 状态查询
    # ============================================================

    def get_status(self) -> Dict[str, Any]:
        """获取执行器状态。"""
        return {
            "project_root": str(self.project_root),
            "supervisor": self._supervisor.get_status(),
            "deployer": self._deployer.get_status(),
            "bug_patterns": len(self._bug_kb._patterns),
        }

    def get_knowledge_base(self) -> List[Dict]:
        """获取自反思知识库。"""
        kb_path = self._knowledge_dir / "evolution_reflections.jsonl"
        if not kb_path.exists():
            return []
        try:
            entries = []
            with open(kb_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
            return entries
        except Exception:
            return []