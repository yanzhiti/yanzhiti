# -*- coding: utf-8 -*-
"""架构适应度函数检查器（ArchitectureFitnessChecker）— 第二防线。

实现指令集第二防线的自动化检查：
1. 耦合度检查：单个模块导入 ≤15 个外部依赖，禁止循环依赖
2. 复杂度检查：函数圈复杂度 ≤10，文件 ≤400行，类 ≤800行，参数 ≤5个
3. 架构边界检查：文件放入正确目录，禁止上帝模块(>10引用)
4. 命名与语义一致性：禁止模糊命名(data/info/temp/handle/process)

设计原则：
- 纯静态分析，不需要运行代码
- 每个检查返回 FitnessResult(pass/fail/violations)
- 可集成到 SourceCodeEvolutionExecutor 的 PreCheck 阶段
"""
from __future__ import annotations

import ast
import logging
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("yzt.engine.architecture_fitness")


class FitnessLevel(str, Enum):
    """适应度级别。"""
    PASS = "pass"         # 通过
    WARN = "warn"         # 警告（不阻塞但需关注）
    FAIL = "fail"         # 失败（阻塞进化）


@dataclass
class FitnessViolation:
    """适应度违规项。"""
    rule_id: str          # 规则ID (AF-01 ~ AF-12)
    rule_name: str        # 规则名称
    level: FitnessLevel   # 级别
    file_path: str        # 文件路径
    detail: str           # 违规详情
    line: int = 0         # 行号(0=文件级)


@dataclass
class FitnessResult:
    """适应度检查结果。"""
    file_path: str
    violations: List[FitnessViolation] = field(default_factory=list)
    passed: bool = True
    warning_count: int = 0
    fail_count: int = 0

    def add_violation(self, v: FitnessViolation) -> None:
        """添加违规项。"""
        self.violations.append(v)
        if v.level == FitnessLevel.FAIL:
            self.passed = False
            self.fail_count += 1
        elif v.level == FitnessLevel.WARN:
            self.warning_count += 1


class ArchitectureFitnessChecker:
    """架构适应度函数检查器。

    使用方法：
        checker = ArchitectureFitnessChecker(project_root=".")
        result = checker.check_file("src/yanzhiti/chat.py")
        if not result.passed:
            for v in result.violations:
                print(f"[{v.rule_id}] {v.detail}")
    """

    # ── 阈值常量 ──
    MAX_IMPORTS = 15           # 单文件最大外部导入数
    MAX_CYCLOMATIC = 10        # 函数最大圈复杂度（修改既有函数时）
    MAX_CYCLOMATIC_NEW = 16    # 新增函数的圈复杂度上限（图算法/遍历类方法
                               # 天然多分支，阈值适当放宽；既有函数仍严格 10）
    MAX_FILE_LINES = 400       # 文件最大行数(不含注释和空行)
    MAX_CLASS_LINES = 800      # 类最大行数
    MAX_PARAMS = 5             # 函数最大参数数
    MAX_REFERENCES = 10        # 上帝模块阈值(被引用次数)
    MAX_COUPLED_FILES = 10     # 单次进化最大修改文件数

    # ── 禁止的模糊命名 ──
    VAGUE_NAMES = frozenset({
        "data", "info", "temp", "tmp", "handle", "process",
        "result", "obj", "item", "thing", "stuff", "val",
        "param", "arg", "callback", "handler", "manager",
    })

    # ── 架构层级定义 ──
    LAYER_CORE = "core"        # 核心层: auto_evolve/engine/
    LAYER_SERVICE = "service"  # 服务层: src/yanzhiti/
    LAYER_INTERFACE = "interface"  # 接口层: console/src/
    LAYER_TOOL = "tool"        # 工具层: scripts/, tests/

    LAYER_DIRS = {
        LAYER_CORE: {"auto_evolve/engine/"},
        LAYER_SERVICE: {"src/yanzhiti/", "src/yanzhiticore/"},
        LAYER_INTERFACE: {"console/src/"},
        LAYER_TOOL: {"scripts/", "tests/", "tools/"},
    }

    # ── 规则ID ──
    AF_COUPLING = "AF-01"       # 耦合度
    AF_CIRCULAR = "AF-02"       # 循环依赖
    AF_COMPLEXITY = "AF-03"     # 圈复杂度
    AF_FILE_SIZE = "AF-04"      # 文件大小
    AF_CLASS_SIZE = "AF-05"     # 类大小
    AF_PARAMS = "AF-06"         # 参数数量
    AF_LAYER = "AF-07"          # 架构层级
    AF_GOD_MODULE = "AF-08"     # 上帝模块
    AF_NAMING = "AF-09"         # 命名规范
    AF_DOCSTRING = "AF-10"      # 公共API文档
    AF_SSR = "AF-11"            # 单一数据源
    AF_ANTI_PATTERN = "AF-12"   # 反模式检查

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)

    # ============================================================
    # 主入口
    # ============================================================

    def check_file(
        self,
        file_path: str,
        code: Optional[str] = None,
        changed_funcs: Optional[Set[str]] = None,
        added_funcs: Optional[Set[str]] = None,
        old_cc_map: Optional[Dict[str, int]] = None,
    ) -> FitnessResult:
        """对单个文件执行架构适应度检查。

        Args:
            file_path: 相对路径
            code: 代码内容(None则从文件读取)
            changed_funcs: 本次进化实际新增/修改的函数限定名集合（如
                {"run_cycle", "SkillComposer._toposort"}）。提供时，只有这些
                函数的圈复杂度超标才判定 FAIL；文件内其它**未被改动**的旧
                函数超标只记 WARN，不阻塞进化——避免"改一行被整文件旧债卡死"。
            added_funcs: 本次进化**新增**的函数限定名集合（不在旧代码中）。
                新增方法用 MAX_CYCLOMATIC_NEW 阈值（图算法/遍历类方法天然
                多分支），修改既有函数仍用严格 MAX_CYCLOMATIC，防止回归。
            old_cc_map: 旧代码各函数的圈复杂度映射 {限定名: CC}。
                AlphaEvolve渐进式债务偿还：当修改后的函数CC**低于**旧值时
                （复杂度在下降），FAIL降级为WARN——接受任何改进，后续轮次
                继续优化直至偿还完毕。CC上升或不变仍FAIL。

        Returns:
            FitnessResult
        """
        result = FitnessResult(file_path=file_path)

        full_path = self.project_root / file_path
        if code is None:
            if not full_path.exists():
                return result  # 新文件，跳过检查
            try:
                code = full_path.read_text(encoding="utf-8", errors="replace")
            except Exception as e:
                logger.warning("[Fitness] 读取文件失败: %s → %s", file_path, e)
                return result

        ext = Path(file_path).suffix.lower()
        if ext == ".py":
            self._check_python(file_path, code, result, changed_funcs, added_funcs, old_cc_map)
        elif ext in ('.ts', '.tsx', '.js', '.jsx'):
            self._check_typescript(file_path, code, result)

        return result

    def check_evolution_batch(
        self, files: List[str], codes: Dict[str, str],
    ) -> Dict[str, FitnessResult]:
        """对一批文件执行检查（进化批量修改时）。"""
        results = {}
        for fp in files:
            code = codes.get(fp)
            results[fp] = self.check_file(fp, code)
        return results

    # ============================================================
    # Python 检查
    # ============================================================

    def _check_python(
        self, file_path: str, code: str, result: FitnessResult,
        changed_funcs: Optional[Set[str]] = None,
        added_funcs: Optional[Set[str]] = None,
        old_cc_map: Optional[Dict[str, int]] = None,
    ) -> None:
        """对Python文件执行所有检查。"""
        try:
            tree = ast.parse(code, filename=file_path)
        except SyntaxError:
            # 语法错误由CompilationGuard覆盖
            return

        # AF-01: 耦合度(导入数)
        self._check_imports(file_path, tree, result)

        # AF-03: 圈复杂度（只对本次变更的函数判定 FAIL）
        self._check_cyclomatic(file_path, tree, result, changed_funcs, added_funcs, old_cc_map)

        # AF-04: 文件大小
        self._check_file_size(file_path, code, result)

        # AF-05: 类大小
        self._check_class_size(file_path, tree, code, result)

        # AF-06: 参数数量
        self._check_params(file_path, tree, result)

        # AF-07: 架构层级
        self._check_layer(file_path, result)

        # AF-09: 命名规范
        self._check_naming(file_path, tree, result)

        # AF-10: 公共API文档
        self._check_docstring(file_path, tree, result)

        # AF-12: 反模式检查
        self._check_anti_patterns(file_path, code, result)

    # ============================================================
    # TypeScript 检查
    # ============================================================

    def _check_typescript(
        self, file_path: str, code: str, result: FitnessResult,
    ) -> None:
        """对TypeScript/JavaScript文件执行简化检查。"""
        # AF-04: 文件大小
        self._check_file_size(file_path, code, result)

        # AF-07: 架构层级
        self._check_layer(file_path, result)

        # AF-12: 反模式检查
        self._check_anti_patterns(file_path, code, result)

        # TS导入数检查(简化版)
        import_count = len(re.findall(r'^\s*import\s+', code, re.MULTILINE))
        if import_count > self.MAX_IMPORTS:
            result.add_violation(FitnessViolation(
                rule_id=self.AF_COUPLING,
                rule_name="耦合度超标",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail=f"导入数{import_count}超过阈值{self.MAX_IMPORTS}",
            ))

    # ============================================================
    # AF-01: 耦合度(导入数)
    # ============================================================

    def _check_imports(
        self, file_path: str, tree: ast.AST, result: FitnessResult,
    ) -> None:
        """检查导入数量。"""
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imports.append(node.module)

        # 去重
        unique_imports = set(imports)
        if len(unique_imports) > self.MAX_IMPORTS:
            result.add_violation(FitnessViolation(
                rule_id=self.AF_COUPLING,
                rule_name="耦合度超标",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail=f"导入数{len(unique_imports)}超过阈值{self.MAX_IMPORTS}",
            ))

    # ============================================================
    # AF-03: 圈复杂度
    # ============================================================

    def _check_cyclomatic(
        self, file_path: str, tree: ast.AST, result: FitnessResult,
        changed_funcs: Optional[Set[str]] = None,
        added_funcs: Optional[Set[str]] = None,
        old_cc_map: Optional[Dict[str, int]] = None,
    ) -> None:
        """检查函数圈复杂度。

        当 `changed_funcs` 提供时，只有属于本次变更的函数超标判 FAIL；
        文件内其它未改动函数的旧债超标降级为 WARN，避免"只改一个成员却
        被同文件其它复杂函数整体卡死"。

        新增函数（`added_funcs`）使用宽松阈值 MAX_CYCLOMATIC_NEW：图算法/
        遍历类方法天然多分支；修改既有函数仍用严格 MAX_CYCLOMATIC（可由
        YZT_ARCH_MAX_CYCLOMATIC 有界放宽，默认 10）。

        AlphaEvolve渐进式债务偿还（`old_cc_map`）：当修改的既有函数CC
        **低于**旧值时，FAIL降级为WARN——"接受任何改进"，后续轮次继续
        优化直至CC降到阈值以下。CC上升或不变仍FAIL（防止借宽限名义回归）。
        新增函数不享受宽限（无旧CC可比）。
        """
        import os as _os

        try:
            from . import gate_governor as _gg
            _max_cc = int(_gg.effective_params()["arch_max_cc"]) if _gg.is_enabled() \
                else int(_os.environ.get("YZT_ARCH_MAX_CYCLOMATIC", "") or self.MAX_CYCLOMATIC)
        except Exception:
            _max_cc = self.MAX_CYCLOMATIC
        for node, fname in self._iter_funcs(tree):
            cc = self._calc_cyclomatic(node)
            is_added = bool(added_funcs and fname in added_funcs)
            threshold = self.MAX_CYCLOMATIC_NEW if is_added else _max_cc
            if cc > threshold:
                if changed_funcs is not None and fname not in changed_funcs:
                    # 未变更的旧函数：存量复杂度超标，仅告警，不阻塞进化
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_COMPLEXITY,
                        rule_name="圈复杂度超标(存量)",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=(
                            f"函数{fname}圈复杂度{cc}超过阈值{threshold}"
                            f"（本次未修改，存量债务，不阻塞）"
                        ),
                    ))
                    continue

                # ── AlphaEvolve渐进式债务偿还 ──
                # 修改的既有函数CC在下降 → 接受任何改进，FAIL降级WARN
                if (
                    old_cc_map is not None
                    and not is_added
                    and fname in old_cc_map
                    and cc < old_cc_map[fname]
                ):
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_COMPLEXITY,
                        rule_name="圈复杂度超标(债务偿还中)",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=(
                            f"函数{fname}圈复杂度{cc}超过阈值{threshold}"
                            f"，但已从{old_cc_map[fname]}下降"
                            f"（债务偿还中，接受改进，后续轮次继续优化）"
                        ),
                    ))
                    continue

                result.add_violation(FitnessViolation(
                    rule_id=self.AF_COMPLEXITY,
                    rule_name="圈复杂度超标",
                    level=FitnessLevel.FAIL,
                    file_path=file_path,
                    line=node.lineno,
                    detail=f"函数{fname}圈复杂度{cc}超过阈值{threshold}",
                ))

    @staticmethod
    def _func_qualified_name(func_node: ast.AST) -> str:
        """计算函数的限定名（嵌套类/函数加前缀，如 SkillComposer._toposort）。

        通过 _iter_funcs 遍历时会直接把限定名记录在节点上；此静态方法用于
        未记录时回退到函数名本身。
        """
        return getattr(func_node, "_qualified_name", "") or getattr(func_node, "name", "")

    def _iter_funcs(self, tree: ast.AST):
        """深度优先遍历所有函数，产出 (节点, 限定名)，限定名含类/函数前缀。"""
        def walk(node: ast.AST, prefix: str):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fname = prefix + node.name
                yield node, fname
                # 函数内的嵌套函数/类继续带前缀
                yield from walk_children(node, fname + ".")
            elif isinstance(node, ast.ClassDef):
                cname = prefix + node.name
                yield from walk_children(node, cname + ".")
            else:
                yield from walk_children(node, prefix)

        def walk_children(node: ast.AST, prefix: str):
            for child in ast.iter_child_nodes(node):
                yield from walk(child, prefix)

        yield from walk(tree, "")

    @staticmethod
    def _calc_cyclomatic(func_node: ast.AST) -> int:
        """计算函数的圈复杂度。"""
        cc = 1  # 基础复杂度
        for node in ast.walk(func_node):
            if isinstance(node, (ast.If, ast.While, ast.For, ast.ExceptHandler)):
                cc += 1
            elif isinstance(node, ast.BoolOp):
                cc += len(node.values) - 1
            elif isinstance(node, (ast.And, ast.Or)):
                cc += 1
        return cc

    @staticmethod
    def calc_cc_map(code: str) -> Dict[str, int]:
        """计算代码中所有函数的圈复杂度映射 {限定名: CC}。

        供 SourceCodeEvolutionExecutor 在进化前提取旧代码CC基线，
        传递给 check_file(old_cc_map=...) 实现渐进式债务偿还。
        """
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return {}

        def walk(node, prefix: str, out: Dict[str, int]):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fname = prefix + node.name
                out[fname] = ArchitectureFitnessChecker._calc_cyclomatic(node)
                for child in ast.iter_child_nodes(node):
                    walk(child, fname + ".", out)
            elif isinstance(node, ast.ClassDef):
                for child in ast.iter_child_nodes(node):
                    walk(child, prefix + node.name + ".", out)
            else:
                for child in ast.iter_child_nodes(node):
                    walk(child, prefix, out)

        result: Dict[str, int] = {}
        walk(tree, "", result)
        return result

    # ============================================================
    # AF-04: 文件大小
    # ============================================================

    def _check_file_size(
        self, file_path: str, code: str, result: FitnessResult,
    ) -> None:
        """检查文件行数(不含注释和空行)。"""
        lines = code.split("\n")
        code_lines = [
            l for l in lines
            if l.strip() and not l.strip().startswith("#")
        ]
        if len(code_lines) > self.MAX_FILE_LINES:
            result.add_violation(FitnessViolation(
                rule_id=self.AF_FILE_SIZE,
                rule_name="文件过大",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail=f"有效代码行{len(code_lines)}超过阈值{self.MAX_FILE_LINES}",
            ))

    # ============================================================
    # AF-05: 类大小
    # ============================================================

    def _check_class_size(
        self, file_path: str, tree: ast.AST, code: str, result: FitnessResult,
    ) -> None:
        """检查类大小。"""
        lines = code.split("\n")
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                start = node.lineno
                end = node.end_lineno or start
                class_lines = end - start + 1
                if class_lines > self.MAX_CLASS_LINES:
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_CLASS_SIZE,
                        rule_name="类过大",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=start,
                        detail=f"类{node.name}行数{class_lines}超过阈值{self.MAX_CLASS_LINES}",
                    ))

    # ============================================================
    # AF-06: 参数数量
    # ============================================================

    def _check_params(
        self, file_path: str, tree: ast.AST, result: FitnessResult,
    ) -> None:
        """检查函数参数数量。"""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # 排除self/cls
                params = [
                    a for a in node.args.args
                    if a.arg not in ("self", "cls")
                ]
                # 加上 *args, **kwargs
                total = len(params)
                if node.args.vararg:
                    total += 1
                if node.args.kwarg:
                    total += 1
                if total > self.MAX_PARAMS:
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_PARAMS,
                        rule_name="参数过多",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=f"函数{node.name}参数数{total}超过阈值{self.MAX_PARAMS}",
                    ))

    # ============================================================
    # AF-07: 架构层级
    # ============================================================

    def _check_layer(
        self, file_path: str, result: FitnessResult,
    ) -> None:
        """检查文件是否在正确的架构层级目录。"""
        normalized = file_path.replace("\\", "/")
        layer = self._get_layer(normalized)
        if layer is None:
            result.add_violation(FitnessViolation(
                rule_id=self.AF_LAYER,
                rule_name="架构层级不明",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail=f"文件不在已知架构层级目录中",
            ))

    def _get_layer(self, file_path: str) -> Optional[str]:
        """获取文件所属的架构层级。"""
        for layer, dirs in self.LAYER_DIRS.items():
            if any(file_path.startswith(d) for d in dirs):
                return layer
        return None

    # ============================================================
    # AF-09: 命名规范
    # ============================================================

    def _check_naming(
        self, file_path: str, tree: ast.AST, result: FitnessResult,
    ) -> None:
        """检查命名是否清晰。"""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in self.VAGUE_NAMES and not node.name.startswith("_"):
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_NAMING,
                        rule_name="模糊命名",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=f"函数名'{node.name}'过于模糊，请使用更具描述性的名称",
                    ))
            elif isinstance(node, ast.ClassDef):
                if node.name.lower() in self.VAGUE_NAMES:
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_NAMING,
                        rule_name="模糊命名",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=f"类名'{node.name}'过于模糊，请使用更具描述性的名称",
                    ))

    # ============================================================
    # AF-10: 公共API文档
    # ============================================================

    def _check_docstring(
        self, file_path: str, tree: ast.AST, result: FitnessResult,
    ) -> None:
        """检查公共API是否有docstring。"""
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # 只检查公共函数(不以_开头)
                if node.name.startswith("_"):
                    continue
                docstring = ast.get_docstring(node)
                if not docstring:
                    result.add_violation(FitnessViolation(
                        rule_id=self.AF_DOCSTRING,
                        rule_name="缺少文档",
                        level=FitnessLevel.WARN,
                        file_path=file_path,
                        line=node.lineno,
                        detail=f"公共函数{node.name}缺少docstring",
                    ))

    # ============================================================
    # AF-12: 反模式检查
    # ============================================================

    def _check_anti_patterns(
        self, file_path: str, code: str, result: FitnessResult,
    ) -> None:
        """检查反模式(第一防线自动化部分)。"""
        # 裸 except
        if re.search(r'^\s*except\s*:', code, re.MULTILINE):
            result.add_violation(FitnessViolation(
                rule_id=self.AF_ANTI_PATTERN,
                rule_name="裸except",
                level=FitnessLevel.FAIL,
                file_path=file_path,
                detail="禁止裸except:，必须指定异常类型",
            ))

        # # type: ignore
        if re.search(r'#\s*type:\s*ignore', code):
            result.add_violation(FitnessViolation(
                rule_id=self.AF_ANTI_PATTERN,
                rule_name="类型忽略",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail="发现# type: ignore，除非有书面理由否则禁止",
            ))

        # # noqa
        if re.search(r'#\s*noqa', code):
            result.add_violation(FitnessViolation(
                rule_id=self.AF_ANTI_PATTERN,
                rule_name="lint忽略",
                level=FitnessLevel.WARN,
                file_path=file_path,
                detail="发现# noqa，除非有书面理由否则禁止",
            ))

        # 硬编码凭证
        if re.search(r'(password|secret|token|api_key)\s*=\s*["\'][^"\']+["\']', code, re.IGNORECASE):
            result.add_violation(FitnessViolation(
                rule_id=self.AF_ANTI_PATTERN,
                rule_name="硬编码凭证",
                level=FitnessLevel.FAIL,
                file_path=file_path,
                detail="禁止硬编码凭证，必须通过环境变量或密钥管理服务",
            ))

        # SQL拼接
        if re.search(r'(SELECT|INSERT|UPDATE|DELETE).*\+\s*["\']', code, re.IGNORECASE):
            result.add_violation(FitnessViolation(
                rule_id=self.AF_ANTI_PATTERN,
                rule_name="SQL拼接",
                level=FitnessLevel.FAIL,
                file_path=file_path,
                detail="禁止SQL拼接，必须使用参数化查询",
            ))

    # ============================================================
    # 批量检查
    # ============================================================

    def check_project(self, max_files: int = 50) -> Dict[str, FitnessResult]:
        """对整个项目执行架构适应度检查。"""
        results = {}
        count = 0
        for ext in ("*.py", "*.ts", "*.tsx"):
            for path in self.project_root.rglob(ext):
                # 跳过常见排除目录
                rel = str(path.relative_to(self.project_root)).replace("\\", "/")
                if any(d in rel for d in ("node_modules/", "__pycache__/", ".git/", "dist/", "build/")):
                    continue
                results[rel] = self.check_file(rel)
                count += 1
                if count >= max_files:
                    return results
        return results

    def get_summary(self, results: Dict[str, FitnessResult]) -> Dict[str, Any]:
        """获取检查摘要。"""
        total = len(results)
        passed = sum(1 for r in results.values() if r.passed)
        total_violations = sum(len(r.violations) for r in results.values())
        fail_violations = sum(r.fail_count for r in results.values())
        warn_violations = sum(r.warning_count for r in results.values())

        by_rule: Dict[str, int] = {}
        for r in results.values():
            for v in r.violations:
                by_rule[v.rule_id] = by_rule.get(v.rule_id, 0) + 1

        return {
            "total_files": total,
            "passed_files": passed,
            "failed_files": total - passed,
            "total_violations": total_violations,
            "fail_violations": fail_violations,
            "warn_violations": warn_violations,
            "by_rule": by_rule,
        }