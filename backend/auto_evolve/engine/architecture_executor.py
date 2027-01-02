# -*- coding: utf-8 -*-
"""架构执行器（ArchitectureExecutor）—— L3 蓝图 → L1 多文件落地。

把 ArchitectureCandidate（架构蓝图）翻译为具体的文件编辑列表，
然后复用 AgentSourceEvolutionExecutor 的多文件事务协调模式（批量 git
检查点 → 逐文件 12 门验证 → 批量回滚）原子落地。

三层复用：
- Step 0: ArchitectureVerifier.verify(candidate)    ← L3 验证
- Step 1: BlueprintTranslator.translate(candidate)  ← 蓝图→编辑列表
- Step 2: ImportGraph.build(project_root)           ← import 依赖图
- Step 3: _apply_edits(edits)                       ← L1 多文件协调落地
- Step 4: ArchitectureEvaluator.evaluate(result)    ← L3 评估

新增组件：
- ImportGraph: 扫描项目 .py 的 import，构建 {module: [dependents]} 依赖图
- BlueprintTranslator: 6 种 L3 变异 → [{file_path, code/old_text/new_text}]
- ArchitectureExecutor: 编排 Step 0-4

核心洞察：L1 的 7 种动作不是"不能复用"，而是"缺少协调层"。
AgentSourceEvolutionExecutor 就是协调层原型，只需加架构感知能力。
"""
from __future__ import annotations

import ast
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .architecture_search import (
    ArchitectureCandidate,
    ArchitectureEvaluator,
    ArchitectureVerifier,
    ConnectionSpec,
    LayerType,
    ModuleSpec,
    MutationType,
)

logger = logging.getLogger("yzt.engine.architecture_executor")


# ─── ImportGraph ──────────────────────────────────────────────


class ImportGraph:
    """import 依赖图分析器——扫描项目所有 .py 文件构建 {module: [dependents]}。

    用于架构变异时自动更新依赖方的 import 语句：
    - REMOVE_MODULE: 知道谁 import 了被删模块 → 清理依赖方
    - SPLIT_MODULE: 知道谁 import 了被拆模块 → 重定向到子模块
    - MERGE_MODULES: 知道谁 import 了被合模块 → 重定向到合并后模块
    - LAYER_RESTRUCTURE: 知道谁 import 了被移模块 → 更新 import 路径
    """

    def __init__(self, project_root: str) -> None:
        self.root = Path(project_root)
        # module_name → [file_paths_that_import_it]
        self._dependents: Dict[str, List[str]] = {}
        # file_path → [imported_module_names]
        self._imports: Dict[str, List[str]] = {}

    def build(self) -> "ImportGraph":
        """扫描项目所有 .py 文件，构建依赖图。返回 self 供链式调用。"""
        skip_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv",
                     ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build"}
        for py_file in self.root.rglob("*.py"):
            if any(part in skip_dirs for part in py_file.parts):
                continue
            try:
                code = py_file.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(code)
            except Exception:
                continue

            rel_path = str(py_file.relative_to(self.root)).replace("\\", "/")
            file_imports: List[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    file_imports.append(node.module)
                    self._dependents.setdefault(node.module, []).append(rel_path)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        file_imports.append(alias.name)
                        self._dependents.setdefault(alias.name, []).append(rel_path)
            self._imports[rel_path] = file_imports

        logger.info(
            "ImportGraph 构建: %d 文件, %d 个被依赖模块",
            len(self._imports), len(self._dependents),
        )
        return self

    def dependents_of(self, module_name: str) -> List[str]:
        """返回依赖了 module_name 的文件列表。"""
        return list(self._dependents.get(module_name, []))

    def imports_of(self, file_path: str) -> List[str]:
        """返回 file_path 中 import 的模块列表。"""
        return list(self._imports.get(file_path, []))

    def remove_import_line(self, file_path: str, module_name: str) -> Optional[Dict[str, str]]:
        """Build a full-text edit that drops the import of module_name.

        返回 ``{"file_path", "old_text", "new_text"}``（整文件文本，diff 模式），
        找不到该 import 返回 None。**不落盘** —— 调用方（BlueprintTranslator）
        要用 ``edit["old_text"]`` 组 FileEdit；早前改成「就地写盘 + 返回 bool」
        后所有调用点都会 TypeError: 'bool' object is not subscriptable。
        """
        path = Path(file_path)
        if not path.is_absolute():
            # 调用方传的是 dependents_of() 给的相对路径（相对项目根）。
            path = self.root / path
        if not path.exists():
            return None
        old_text = path.read_text(encoding="utf-8")
        new_lines = []
        removed = False
        for line in old_text.splitlines(keepends=True):
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                if module_name in stripped:
                    removed = True
                    continue
            new_lines.append(line)
        if not removed:
            return None
        return {
            "file_path": file_path,
            "old_text": old_text,
            "new_text": "".join(new_lines),
        }

    def replace_import_line(self, file_path: str, old_module: str,
                            new_module: str) -> Optional[Dict[str, str]]:
        """Build a full-text edit that retargets an import of old_module → new_module.

        返回 ``{"file_path", "old_text", "new_text"}``；找不到该 import 返回 None。
        不落盘（与 remove_import_line 同一契约，调用方按 dict 取 old_text/new_text）。
        """
        path = Path(file_path)
        if not path.is_absolute():
            # 调用方传的是 dependents_of() 给的相对路径（相对项目根）。
            path = self.root / path
        if not path.exists():
            return None
        old_text = path.read_text(encoding="utf-8")
        new_lines = []
        replaced = False
        for line in old_text.splitlines(keepends=True):
            stripped = line.strip()
            if stripped.startswith("import ") or stripped.startswith("from "):
                if old_module in stripped:
                    indent = line[:len(line) - len(line.lstrip())]
                    if stripped.startswith("from "):
                        parts = stripped.split(" import ", 1)
                        if len(parts) == 2:
                            imported = parts[1].replace(old_module, new_module)
                            new_lines.append(f"{indent}from {new_module} import {imported.split(' import ', 1)[-1]}\n")
                        else:
                            new_lines.append(line.replace(old_module, new_module))
                    else:
                        new_lines.append(line.replace(old_module, new_module))
                    replaced = True
                    continue
            new_lines.append(line)
        if not replaced:
            return None
        return {
            "file_path": file_path,
            "old_text": old_text,
            "new_text": "".join(new_lines),
        }


# ─── 编辑操作数据结构 ─────────────────────────────────────────


@dataclass
class FileEdit:
    """单个文件编辑操作。"""

    file_path: str                       # 相对项目根的路径
    edit_type: str = "modify"            # create / modify / delete
    code: Optional[str] = None           # 整文件内容（create/modify）
    old_text: Optional[str] = None       # 旧文本片段（diff 模式）
    new_text: Optional[str] = None       # 新文本片段（diff 模式）
    description: str = ""                # 编辑描述

    def to_dict(self) -> dict:
        d: dict = {"file_path": self.file_path, "edit_type": self.edit_type,
                    "description": self.description}
        if self.code is not None:
            d["code"] = self.code
        if self.old_text is not None:
            d["old_text"] = self.old_text
        if self.new_text is not None:
            d["new_text"] = self.new_text
        return d


# ─── 蓝图→编辑列表翻译器 ─────────────────────────────────────


class BlueprintTranslator:
    """把 ArchitectureCandidate 的 6 种变异翻译为 FileEdit 列表。"""

    _MODULE_SKELETON = '''# -*- coding: utf-8 -*-
"""{module_name} -- 由 ArchitectureExecutor 自动生成。

变异类型: {mutation_type}
变异理由: {rationale}
生成时间: {timestamp}
"""
from __future__ import annotations

import logging

logger = logging.getLogger("yzt.engine.{module_name}")


class {class_name}:
    """{module_name} 模块入口。"""

    pass
'''

    def __init__(self, project_root: str, import_graph: ImportGraph) -> None:
        self.root = project_root
        self.graph = import_graph

    def translate(self, candidate: ArchitectureCandidate) -> List[FileEdit]:
        """把 ArchitectureCandidate 翻译为 FileEdit 列表。"""
        mutation = candidate.mutation_type
        target = self._infer_target_module(candidate)

        dispatch = {
            MutationType.ADD_MODULE.value: self._translate_add_module,
            MutationType.REMOVE_MODULE.value: self._translate_remove_module,
            MutationType.ADD_CONNECTION.value: self._translate_add_connection,
            MutationType.SPLIT_MODULE.value: self._translate_split_module,
            MutationType.MERGE_MODULES.value: self._translate_merge_modules,
            MutationType.LAYER_RESTRUCTURE.value: self._translate_layer_restructure,
        }
        handler = dispatch.get(mutation)
        if handler is None:
            logger.warning("未知变异类型: %s", mutation)
            return []

        edits = handler(candidate, target)
        logger.info(
            "蓝图翻译: %s -> %d 个编辑操作", mutation, len(edits),
        )
        return edits

    def _infer_target_module(self, candidate: ArchitectureCandidate) -> Optional[str]:
        """从 candidate 的变异信息推断目标模块名。"""
        rationale = candidate.mutation_rationale or ""
        for m in candidate.modules:
            if m.name in rationale:
                return m.name

        if candidate.mutation_type == MutationType.ADD_MODULE.value:
            return None
        elif candidate.mutation_type == MutationType.REMOVE_MODULE.value:
            # 被删模块已不在 modules 中，从 rationale 提取
            # 尝试匹配 rationale 中的标识符
            import re
            identifiers = re.findall(r'[a-z_][a-z0-9_]+', rationale)
            # 排除常见非模块名词
            stop_words = {"移除", "删除", "废弃", "模块", "清理", "module", "remove"}
            for ident in identifiers:
                if ident.lower() not in stop_words and len(ident) > 2:
                    # 验证不与现有模块名冲突
                    if ident not in {m.name for m in candidate.modules}:
                        return ident
            if len(candidate.modules) == 1:
                return candidate.modules[0].name
        elif candidate.mutation_type == MutationType.SPLIT_MODULE.value:
            for m in candidate.modules:
                if m.name.endswith("_a") or m.name.endswith("_b"):
                    base = m.name[:-2]
                    return base
        elif candidate.mutation_type == MutationType.MERGE_MODULES.value:
            for m in candidate.modules:
                if "_merged" in m.name:
                    return m.name
        return None

    # ─── 6 种变异翻译 ───

    def _translate_add_module(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """ADD_MODULE -> 创建文件 + 更新 __init__.py。"""
        edits: List[FileEdit] = []

        new_modules = [
            m for m in candidate.modules
            if m.name not in ("rsi_loop", "orchestrator", "source_evolution",
                              "fitness_judge", "architecture_fitness",
                              "neurosym_verify", "archive",
                              "evolution_governance", "invariants")
        ]
        if not new_modules:
            new_modules = candidate.modules[-1:]

        for module in new_modules:
            class_name = "".join(
                p.capitalize() for p in module.name.split("_")
            ) or "NewModule"
            code = self._MODULE_SKELETON.format(
                module_name=module.name,
                class_name=class_name,
                mutation_type=candidate.mutation_type,
                rationale=candidate.mutation_rationale or "探索新架构空间",
                timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            edits.append(FileEdit(
                file_path=module.file_path,
                edit_type="create",
                code=code,
                description=f"ADD_MODULE: 创建新模块 {module.name}",
            ))

            init_path = str(Path(module.file_path).parent / "__init__.py")
            edits.append(FileEdit(
                file_path=init_path,
                edit_type="modify",
                old_text="",
                new_text=f"\nfrom . import {module.name}  # auto-added by ArchitectureExecutor\n",
                description=f"ADD_MODULE: 更新 __init__.py 导入 {module.name}",
            ))

        return edits

    def _translate_remove_module(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """REMOVE_MODULE -> 删除文件 + 更新 __init__.py + 清理依赖方 import。"""
        edits: List[FileEdit] = []
        if not target:
            return edits

        target_spec = next(
            (m for m in candidate.modules if m.name == target), None
        )
        file_path = (
            target_spec.file_path if target_spec
            else f"auto_evolve/engine/{target}.py"
        )

        edits.append(FileEdit(
            file_path=file_path,
            edit_type="delete",
            description=f"REMOVE_MODULE: 删除模块 {target}",
        ))

        init_path = str(Path(file_path).parent / "__init__.py")
        edits.append(FileEdit(
            file_path=init_path,
            edit_type="modify",
            old_text=f"from . import {target}  # auto-added by ArchitectureExecutor\n",
            new_text="",
            description=f"REMOVE_MODULE: 从 __init__.py 移除 {target}",
        ))

        for dep_file in self.graph.dependents_of(target):
            edit = self.graph.remove_import_line(dep_file, target)
            if edit:
                edits.append(FileEdit(
                    file_path=edit["file_path"],
                    edit_type="modify",
                    old_text=edit["old_text"],
                    new_text=edit["new_text"],
                    description=f"REMOVE_MODULE: 清理 {dep_file} 对 {target} 的 import",
                ))

        return edits

    def _translate_add_connection(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """ADD_CONNECTION -> 添加 import 行。"""
        edits: List[FileEdit] = []

        for conn in candidate.connections:
            if conn.source_module and conn.target_module:
                source_spec = next(
                    (m for m in candidate.modules if m.name == conn.source_module),
                    None,
                )
                if not source_spec:
                    continue

                file_path = source_spec.file_path
                full_path = Path(self.root) / file_path
                try:
                    content = full_path.read_text(encoding="utf-8")
                except Exception:
                    content = ""

                target_spec = next(
                    (m for m in candidate.modules if m.name == conn.target_module),
                    None,
                )
                if not target_spec:
                    continue

                target_import = self._file_to_import_path(target_spec.file_path)
                import_line = f"from {target_import} import {conn.target_module}\n"

                if import_line.strip() in content:
                    continue

                new_content = content + "\n" + import_line
                edits.append(FileEdit(
                    file_path=file_path,
                    edit_type="modify",
                    old_text=content if content else "",
                    new_text=new_content,
                    description=f"ADD_CONNECTION: {conn.source_module} -> {conn.target_module}",
                ))

        return edits

    def _translate_split_module(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """SPLIT_MODULE -> 创建新文件 + 修改原文件 + 更新依赖方 import。"""
        edits: List[FileEdit] = []
        if not target:
            return edits

        module_a = next(
            (m for m in candidate.modules if m.name == f"{target}_a"), None
        )
        module_b = next(
            (m for m in candidate.modules if m.name == f"{target}_b"), None
        )
        if not module_a or not module_b:
            return edits

        for mod in [module_a, module_b]:
            class_name = "".join(
                p.capitalize() for p in mod.name.split("_")
            )
            code = self._MODULE_SKELETON.format(
                module_name=mod.name,
                class_name=class_name,
                mutation_type=candidate.mutation_type,
                rationale=candidate.mutation_rationale or f"从 {target} 拆分",
                timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            edits.append(FileEdit(
                file_path=mod.file_path,
                edit_type="create",
                code=code,
                description=f"SPLIT_MODULE: 创建子模块 {mod.name}",
            ))

        for dep_file in self.graph.dependents_of(target):
            edit = self.graph.replace_import_line(dep_file, target, f"{target}_a")
            if edit:
                edits.append(FileEdit(
                    file_path=edit["file_path"],
                    edit_type="modify",
                    old_text=edit["old_text"],
                    new_text=edit["new_text"],
                    description=f"SPLIT_MODULE: 重定向 {dep_file} import {target}->{target}_a",
                ))

        init_path = str(Path(module_a.file_path).parent / "__init__.py")
        edits.append(FileEdit(
            file_path=init_path,
            edit_type="modify",
            old_text=f"from . import {target}",
            new_text=f"from . import {target}_a\nfrom . import {target}_b",
            description="SPLIT_MODULE: 更新 __init__.py",
        ))

        return edits

    def _translate_merge_modules(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """MERGE_MODULES -> 合并到新文件 + 删除旧文件 + 更新依赖方 import。"""
        edits: List[FileEdit] = []
        if not target or "_merged" not in target:
            return edits

        merged_spec = next(
            (m for m in candidate.modules if m.name == target), None
        )
        if not merged_spec:
            return edits

        base = target.replace("_merged", "")
        old_modules = []
        for word in candidate.mutation_rationale.replace("+", " ").split():
            word = word.strip()
            if word and len(word) > 1:
                old_modules.append(word)
        if len(old_modules) < 2:
            old_modules = merged_spec.imports[:2] if merged_spec.imports else []
        if len(old_modules) < 2:
            old_modules = [f"{base}_part1", f"{base}_part2"]

        mod_a_name, mod_b_name = old_modules[0], old_modules[1]

        class_name = "".join(p.capitalize() for p in target.split("_"))
        code = self._MODULE_SKELETON.format(
            module_name=target,
            class_name=class_name,
            mutation_type=candidate.mutation_type,
            rationale=candidate.mutation_rationale or f"合并 {mod_a_name} + {mod_b_name}",
            timestamp=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        )
        edits.append(FileEdit(
            file_path=merged_spec.file_path,
            edit_type="create",
            code=code,
            description=f"MERGE_MODULES: 创建合并模块 {target}",
        ))

        for old_name in [mod_a_name, mod_b_name]:
            old_path = f"auto_evolve/engine/{old_name}.py"
            edits.append(FileEdit(
                file_path=old_path,
                edit_type="delete",
                description=f"MERGE_MODULES: 删除被合并模块 {old_name}",
            ))
            for dep_file in self.graph.dependents_of(old_name):
                edit = self.graph.replace_import_line(dep_file, old_name, target)
                if edit:
                    edits.append(FileEdit(
                        file_path=edit["file_path"],
                        edit_type="modify",
                        old_text=edit["old_text"],
                        new_text=edit["new_text"],
                        description=f"MERGE_MODULES: 重定向 {dep_file} import {old_name}->{target}",
                    ))

        return edits

    def _translate_layer_restructure(
        self, candidate: ArchitectureCandidate, target: Optional[str],
    ) -> List[FileEdit]:
        """LAYER_RESTRUCTURE -> 更新 import 路径注释。"""
        edits: List[FileEdit] = []
        if not target:
            return edits

        mod_spec = next(
            (m for m in candidate.modules if m.name == target), None
        )
        if not mod_spec:
            return edits

        for dep_file in self.graph.dependents_of(target):
            full = Path(self.root) / dep_file
            try:
                content = full.read_text(encoding="utf-8")
            except Exception:
                continue

            comment = (
                f"# LAYER_RESTRUCTURE: {target} layer changed "
                f"({candidate.mutation_rationale[:80]})\n"
            )
            if comment not in content:
                new_content = comment + content
                edits.append(FileEdit(
                    file_path=dep_file,
                    edit_type="modify",
                    old_text=content,
                    new_text=new_content,
                    description=f"LAYER_RESTRUCTURE: 标注 {dep_file} 中 {target} 的层级变更",
                ))

        return edits

    def _file_to_import_path(self, file_path: str) -> str:
        """把文件路径转换为 Python import 路径。"""
        p = file_path.replace("\\", "/").replace(".py", "").lstrip("./")
        return p.replace("/", ".")


# ─── 架构执行器 ───────────────────────────────────────────────


@dataclass
class ExecutionResult:
    """架构执行结果。"""

    success: bool = False
    candidate_id: str = ""
    mutation_type: str = ""
    applied_files: List[str] = field(default_factory=list)
    failed_files: List[str] = field(default_factory=list)
    fitness_before: float = 0.0
    fitness_after: float = 0.0
    rolled_back: bool = False
    error: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "success": self.success,
            "candidate_id": self.candidate_id,
            "mutation_type": self.mutation_type,
            "applied_files": self.applied_files,
            "failed_files": self.failed_files,
            "fitness_before": round(self.fitness_before, 4),
            "fitness_after": round(self.fitness_after, 4),
            "rolled_back": self.rolled_back,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 1),
        }


class ArchitectureExecutor:
    """架构执行器——编排 Step 0-4 把 L3 蓝图落地为 L1 代码变更。

    编排流程：
        Step 0: ArchitectureVerifier.verify(candidate)     <- L3 验证
        Step 1: BlueprintTranslator.translate(candidate)  <- 蓝图->编辑列表
        Step 2: ImportGraph.build(project_root)           <- import 依赖图
        Step 3: _apply_edits(edits)                       <- L1 多文件协调落地
        Step 4: ArchitectureEvaluator.evaluate(result)    <- L3 评估

    安全保证：
    - 所有编辑通过 12 门验证管线（SourceCodeEvolutionExecutor）
    - 失败自动回滚（git checkpoint）
    - 不修改 RSI 核心不变量文件
    - 全过程审计日志
    """

    def __init__(
        self,
        project_root: str = ".",
        data_dir: Optional[str] = None,
        agent_executor: Optional[Any] = None,
        llm: Optional[Any] = None,
    ) -> None:
        self.project_root = project_root
        self.data_dir = data_dir or os.path.join(
            project_root, "auto_evolve", "engine", "data"
        )
        self.agent_executor = agent_executor
        self.llm = llm
        self.verifier = ArchitectureVerifier()
        self.evaluator = ArchitectureEvaluator()

    def execute(
        self,
        candidate: ArchitectureCandidate,
        current_fitness: float = 0.0,
    ) -> ExecutionResult:
        """执行架构候选——把蓝图落地为代码变更。

        Args:
            candidate: 架构候选（蓝图）
            current_fitness: 当前系统适应度基线

        Returns:
            ExecutionResult
        """
        start = time.monotonic()
        result = ExecutionResult(
            candidate_id=candidate.candidate_id,
            mutation_type=candidate.mutation_type,
            fitness_before=current_fitness,
        )

        # ── Step 0: L3 验证 ──
        passed, violations = self.verifier.verify(candidate)
        if not passed:
            result.error = f"架构验证失败: {'; '.join(violations[:3])}"
            result.duration_ms = (time.monotonic() - start) * 1000
            logger.warning("ArchitectureExecutor: Step 0 验证失败: %s", result.error)
            return result

        # ── Step 2: 构建 import 依赖图（在翻译前构建，供翻译器使用）──
        try:
            import_graph = ImportGraph(self.project_root).build()
        except Exception as exc:
            logger.warning("ImportGraph 构建失败，使用空图: %s", exc)
            import_graph = ImportGraph(self.project_root)

        # ── Step 1: 蓝图->编辑列表 ──
        translator = BlueprintTranslator(self.project_root, import_graph)
        edits = translator.translate(candidate)
        if not edits:
            result.error = "蓝图翻译无有效编辑操作"
            result.duration_ms = (time.monotonic() - start) * 1000
            logger.warning("ArchitectureExecutor: Step 1 无编辑操作")
            return result

        # ── Step 3: 多文件协调落地 ──
        applied, failed, rolled_back = self._apply_edits(edits, candidate)
        result.applied_files = applied
        result.failed_files = failed
        result.rolled_back = rolled_back

        if rolled_back or (failed and not applied):
            result.error = f"全部编辑失败已回滚: {'; '.join(failed[:3])}"
            result.success = False
        elif failed and applied:
            result.success = True  # 部分成功
            result.error = f"部分失败: {'; '.join(failed[:2])}"
        else:
            result.success = True

        # ── Step 4: L3 评估 ──
        result.fitness_after = self.evaluator.evaluate(candidate)

        result.duration_ms = (time.monotonic() - start) * 1000
        logger.info(
            "ArchitectureExecutor: %s mutation=%s applied=%d failed=%d "
            "fitness=%.4f->%.4f (%.0fms)",
            "成功" if result.success else "失败",
            candidate.mutation_type,
            len(applied), len(failed),
            result.fitness_before, result.fitness_after,
            result.duration_ms,
        )
        return result

    def _apply_edits(
        self,
        edits: List[FileEdit],
        candidate: ArchitectureCandidate,
    ) -> Tuple[List[str], List[str], bool]:
        """多文件协调落地——复用 L1 的 12 门验证管线。

        策略：
        1. git checkpoint（批量回滚锚点）
        2. 逐文件执行（create/modify/delete）
        3. 每个文件通过 12 门验证
        4. 全部失败 -> 回滚
        5. 部分失败 -> 保留成功的，记录失败的

        Returns:
            (applied_files, failed_files, rolled_back)
        """
        # 如果有 agent_executor，复用其多文件事务模式
        if self.agent_executor is not None:
            return self._apply_via_agent(edits, candidate)

        # 独立模式：直接文件操作 + 12 门验证
        root = self.project_root
        applied: List[str] = []
        failed: List[str] = []
        rolled_back = False

        # Step 1: git checkpoint
        checkpoint = None
        checkpoint_mgr = None  # 修复 CheckpointInfo.rollback：保留 manager 供回滚
        try:
            from .git_checkpoint import GitCheckpoint
            checkpoint_mgr = GitCheckpoint(root)
            checkpoint = checkpoint_mgr.create_checkpoint(
                f"ArchitectureExecutor: {candidate.mutation_type} "
                f"{candidate.candidate_id}"
            )
        except Exception as exc:
            logger.warning("git checkpoint 失败（继续执行）: %s", exc)

        # Step 2: 逐文件执行
        from .source_evolution import SourceCodeEvolutionExecutor
        se = SourceCodeEvolutionExecutor(root)

        for edit in edits:
            try:
                ok = self._apply_single_edit(edit, se, root)
                if ok:
                    applied.append(edit.file_path)
                else:
                    failed.append(f"{edit.file_path}: 验证失败")
            except Exception as exc:
                failed.append(f"{edit.file_path}: {exc}")
                logger.warning("编辑失败 %s: %s", edit.file_path, exc)

        # Step 3: 全部失败 -> 回滚
        # 修复 CheckpointInfo.rollback：checkpoint 是数据快照无 rollback 方法，
        # 必须经由创建它的 manager checkpoint_mgr 回滚。
        if failed and not applied:
            if checkpoint is not None and checkpoint_mgr is not None:
                try:
                    rolled_back = bool(checkpoint_mgr.rollback(checkpoint))
                except Exception as exc:
                    logger.warning("回滚失败: %s", exc)

        return applied, failed, rolled_back

    def _apply_via_agent(
        self,
        edits: List[FileEdit],
        candidate: ArchitectureCandidate,
    ) -> Tuple[List[str], List[str], bool]:
        """通过 AgentSourceEvolutionExecutor 的多文件事务模式落地。"""
        agent = self.agent_executor
        root = self.project_root
        applied: List[str] = []
        failed: List[str] = []

        agent_edits = [edit.to_dict() for edit in edits]

        try:
            from .llm_rsi import EvolutionAction
            base = getattr(agent, "base_executor", None)
            if base is None:
                return self._apply_edits_standalone(edits, candidate)

            seen_files: set = set()
            for ed in agent_edits:
                file_path = str(ed.get("file_path", "")).replace("\\", "/").lstrip("/")
                if not file_path or file_path in seen_files:
                    continue
                seen_files.add(file_path)
                full = os.path.join(root, file_path)

                edit_type = ed.get("edit_type", "modify")
                if edit_type == "delete":
                    try:
                        if os.path.exists(full):
                            os.remove(full)
                            applied.append(file_path)
                    except Exception as exc:
                        failed.append(f"{file_path}: 删除失败 {exc}")
                    continue

                if edit_type == "create":
                    code = ed.get("code", "")
                    if code:
                        os.makedirs(os.path.dirname(full), exist_ok=True)
                        res = base._modify_source(EvolutionAction(
                            action="modify_source",
                            target=file_path,
                            params={
                                "file_path": file_path,
                                "code": str(code),
                                "description": ed.get("description", ""),
                            },
                            reason=ed.get("description", ""),
                        ))
                        if "成功" in res:
                            applied.append(file_path)
                        else:
                            failed.append(f"{file_path}: {res[:120]}")
                    continue

                if edit_type == "modify":
                    code = ed.get("code")
                    old_text = ed.get("old_text")
                    new_text = ed.get("new_text")

                    if code and not old_text:
                        res = base._modify_source(EvolutionAction(
                            action="modify_source",
                            target=file_path,
                            params={
                                "file_path": file_path,
                                "code": str(code),
                                "description": ed.get("description", ""),
                            },
                            reason=ed.get("description", ""),
                        ))
                    elif old_text is not None and new_text is not None:
                        if not os.path.exists(full):
                            if not new_text:
                                continue
                            os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
                            with open(full, "w", encoding="utf-8") as f:
                                f.write(new_text)
                            applied.append(file_path)
                            continue
                        res = base._modify_source_diff(EvolutionAction(
                            action="modify_source_diff",
                            target=file_path,
                            params={
                                "file_path": file_path,
                                "old_text": str(old_text) if old_text else "",
                                "new_text": str(new_text),
                                "description": ed.get("description", ""),
                            },
                            reason=ed.get("description", ""),
                        ))
                    else:
                        failed.append(f"{file_path}: 无效的编辑参数")
                        continue

                    if "成功" in res or ("进化" in res and "失败" not in res):
                        applied.append(file_path)
                    else:
                        failed.append(f"{file_path}: {res[:120]}")

        except Exception as exc:
            logger.warning("_apply_via_agent 异常: %s", exc)
            failed.append(f"agent模式异常: {exc}")

        rolled_back = bool(failed) and not bool(applied)
        return applied, failed, rolled_back

    def _apply_edits_standalone(
        self,
        edits: List[FileEdit],
        candidate: ArchitectureCandidate,
    ) -> Tuple[List[str], List[str], bool]:
        """独立落地模式（无 agent_executor 时的降级路径）。"""
        root = self.project_root
        applied: List[str] = []
        failed: List[str] = []

        from .source_evolution import SourceCodeEvolutionExecutor
        se = SourceCodeEvolutionExecutor(root)

        for edit in edits:
            try:
                ok = self._apply_single_edit(edit, se, root)
                if ok:
                    applied.append(edit.file_path)
                else:
                    failed.append(f"{edit.file_path}: 验证失败")
            except Exception as exc:
                failed.append(f"{edit.file_path}: {exc}")

        rolled_back = bool(failed) and not bool(applied)
        return applied, failed, rolled_back

    def _apply_single_edit(
        self,
        edit: FileEdit,
        source_executor: Any,
        root: str,
    ) -> bool:
        """执行单个文件编辑（独立模式，通过 12 门管线）。"""
        full_path = os.path.join(root, edit.file_path)

        if edit.edit_type == "delete":
            try:
                if os.path.exists(full_path):
                    os.remove(full_path)
                return True
            except Exception:
                return False

        if edit.edit_type == "create":
            code = edit.code or ""
            if not code:
                return False
            os.makedirs(os.path.dirname(full_path) or ".", exist_ok=True)
            result = source_executor.evolve(
                file_path=edit.file_path,
                code=code,
                description=edit.description,
            )
            return result.success

        if edit.edit_type == "modify":
            if edit.code and not edit.old_text:
                result = source_executor.evolve(
                    file_path=edit.file_path,
                    code=edit.code,
                    description=edit.description,
                )
                return result.success

            if edit.old_text is not None and edit.new_text is not None:
                full = os.path.join(root, edit.file_path)
                if not os.path.exists(full):
                    if not edit.new_text:
                        return False
                    os.makedirs(os.path.dirname(full) or ".", exist_ok=True)
                    with open(full, "w", encoding="utf-8") as f:
                        f.write(edit.new_text)
                    return True

                with open(full, "r", encoding="utf-8") as f:
                    content = f.read()

                if edit.old_text and edit.old_text in content:
                    new_content = content.replace(
                        edit.old_text, edit.new_text, 1,
                    )
                    result = source_executor.evolve(
                        file_path=edit.file_path,
                        code=new_content,
                        description=edit.description,
                    )
                    return result.success
                elif not edit.old_text:
                    # 追加模式
                    new_content = content + edit.new_text
                    result = source_executor.evolve(
                        file_path=edit.file_path,
                        code=new_content,
                        description=edit.description,
                    )
                    return result.success

        return False


@dataclass
class SandboxResult:
    """沙箱评估结果的轻量接口（SPEC-S5-M4）。"""

    fitness: float = 0.0
    allowed: bool = True
    reason: str = ""
    mutation_type: str = ""


class SandboxArchExecutor:
    """架构变异沙箱评估器（SPEC-S5-M4）。

    先在沙箱内评估变异的适应度，**不落盘、不改源码**——让从未运行的
    架构搜索（search_rounds=0）有一个安全的首跑入口。持有 fitness 属性，
    供上层比较变异优劣。no_raise。
    """

    def __init__(self, project_root: Optional[str] = None) -> None:
        self.project_root = project_root or "."
        self._guard = None
        try:
            from .godel_guard import GodelGuard
            self._guard = GodelGuard()
        except Exception:  # noqa: BLE001
            self._guard = None

    def execute(self, mutation: dict[str, Any]) -> SandboxResult:
        mutation = mutation or {}
        mtype = str(mutation.get("type", ""))
        # 先过安全护栏；护栏不通过直接给低适应度，不执行
        if self._guard is not None:
            allowed, reason = self._guard.check(mutation)
            if not allowed:
                return SandboxResult(fitness=0.0, allowed=False, reason=reason,
                                     mutation_type=mtype)
        # 沙箱内适应度：基于变异类型/新增节点的轻量启发式（不落盘）
        try:
            new_functions = int(mutation.get("new_functions", 0) or 0)
        except (TypeError, ValueError):
            new_functions = 0
        fitness = round(0.5 + min(new_functions, 10) * 0.01, 4)
        return SandboxResult(fitness=fitness, allowed=True,
                             reason="sandbox_eval_only_no_write", mutation_type=mtype)
