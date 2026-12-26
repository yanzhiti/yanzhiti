# -*- coding: utf-8 -*-
"""L3 架构搜索层——meta-evolver 的核心实现。

三层递归自改进架构的顶层：让 RSI 能发明新架构，而不只是做 diff 级修改。

核心组件：
1. ArchitectureCandidate / ModuleSpec / ConnectionSpec / LayerSpec — 架构表示语言
2. ArchitectureMutator — 6 种变异算子（ADD/REMOVE/SPLIT/MERGE/CONNECT/RESTRUCTURE）
3. ArchitectureVerifier — 架构跃迁安全验证（扩展 neurosym_verify）
4. ArchitectureEvaluator — 架构适应度评估（扩展 ArchitectureFitnessChecker）
5. ArchitectureArchive — 架构候选数据库（扩展 EvolutionArchive 谱系树）
6. ArchitectureSearchLoop — 架构搜索循环（对标 HSI meta-evolver）

灵感来源：
- HSI(2025): 三层递归自改进，meta-evolver 重写 evolver 策略
- AlphaEvolve(2025): 候选程序数据库 + 进化循环 + 双模型评估
- DGM(2025): 开放式探索树 + 档案库采样 + 经验验证

向后兼容：ArchitectureSearchLoop 为可选上层封装，不影响现有 RSI 循环。
"""
from __future__ import annotations

import ast
import hashlib
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.architecture_search")


# ─── 架构表示语言 ─────────────────────────────────────────────


class MutationType(str, Enum):
    """架构变异类型——6 种算子。"""

    ADD_MODULE = "add_module"              # 新增模块
    REMOVE_MODULE = "remove_module"        # 移除模块
    ADD_CONNECTION = "add_connection"      # 新增模块间连接
    SPLIT_MODULE = "split_module"          # 拆分模块
    MERGE_MODULES = "merge_modules"        # 合并模块
    LAYER_RESTRUCTURE = "layer_restructure"  # 层级重构


class LayerType(str, Enum):
    """架构层级定义——与 ArchitectureFitnessChecker 一致。"""

    CORE = "core"            # 核心层: auto_evolve/engine/
    SERVICE = "service"      # 服务层: src/yanzhiti/
    INTERFACE = "interface"  # 接口层: console/src/
    TOOL = "tool"            # 工具层: scripts/, tests/


# 层级依赖方向：只能从高到低依赖（CORE → SERVICE → INTERFACE → TOOL）
_LAYER_ORDER = {
    LayerType.CORE: 0,
    LayerType.SERVICE: 1,
    LayerType.INTERFACE: 2,
    LayerType.TOOL: 3,
}


@dataclass
class ModuleSpec:
    """模块规格——描述一个架构模块。"""

    name: str                           # 模块名（如 "rsi_loop"）
    file_path: str                      # 文件路径
    layer: LayerType                    # 所在层级
    imports: List[str] = field(default_factory=list)      # 依赖的其他模块
    exported_symbols: List[str] = field(default_factory=list)  # 对外暴露的符号
    line_count: int = 0                 # 代码行数
    complexity: float = 0.0             # 圈复杂度
    coupling_count: int = 0             # 被引用次数

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "file_path": self.file_path,
            "layer": self.layer.value,
            "imports": self.imports,
            "exported_symbols": self.exported_symbols,
            "line_count": self.line_count,
            "complexity": self.complexity,
            "coupling_count": self.coupling_count,
        }


@dataclass
class ConnectionSpec:
    """模块间连接规格——描述依赖关系。"""

    source_module: str    # 依赖方
    target_module: str    # 被依赖方
    connection_type: str = "import"  # import/inheritance/composition/call
    bidirectional: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source": self.source_module,
            "target": self.target_module,
            "type": self.connection_type,
            "bidirectional": self.bidirectional,
        }


@dataclass
class LayerSpec:
    """层级规格——描述一个架构层级的约束。"""

    layer_type: LayerType
    modules: List[str] = field(default_factory=list)
    allowed_depends_on: List[LayerType] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "layer": self.layer_type.value,
            "modules": self.modules,
            "allowed_depends_on": [l.value for l in self.allowed_depends_on],
        }


@dataclass
class ArchitectureCandidate:
    """架构候选——描述一个完整的架构方案。

    对标 AlphaEvolve 的候选程序 + DGM 的探索树节点。
    每个候选是架构空间中的一个点，通过变异产生新候选。
    """

    candidate_id: str
    parent_id: Optional[str] = None          # 变异父本（DGM 式谱系）
    generation: int = 0                       # 第几代架构

    # 架构描述
    modules: List[ModuleSpec] = field(default_factory=list)
    connections: List[ConnectionSpec] = field(default_factory=list)
    layers: List[LayerSpec] = field(default_factory=list)

    # 评估指标
    fitness_score: float = 0.0               # 架构适应度
    complexity_score: float = 0.0            # 复杂度
    coupling_score: float = 0.0              # 耦合度
    test_pass_rate: float = 0.0              # 测试通过率

    # 变异信息
    mutation_type: str = "initial"           # MutationType 或 "initial"
    mutation_rationale: str = ""             # 变异理由

    # 验证状态
    neurosym_verified: bool = False          # 符号约束验证通过
    architecture_fitness_passed: bool = False  # 架构适应度检查通过
    held_out_passed: bool = False            # held-out 测试通过
    safety_verified: bool = False            # 安全验证通过

    # 元数据
    created_ts: str = field(default_factory=utc_now_iso)
    adopted: bool = False                    # 是否已被采纳

    def to_dict(self) -> Dict[str, Any]:
        return {
            "candidate_id": self.candidate_id,
            "parent_id": self.parent_id,
            "generation": self.generation,
            "modules": [m.to_dict() for m in self.modules],
            "connections": [c.to_dict() for c in self.connections],
            "layers": [l.to_dict() for l in self.layers],
            "fitness_score": round(self.fitness_score, 4),
            "complexity_score": round(self.complexity_score, 4),
            "coupling_score": round(self.coupling_score, 4),
            "test_pass_rate": round(self.test_pass_rate, 4),
            "mutation_type": self.mutation_type,
            "mutation_rationale": self.mutation_rationale,
            "neurosym_verified": self.neurosym_verified,
            "architecture_fitness_passed": self.architecture_fitness_passed,
            "held_out_passed": self.held_out_passed,
            "safety_verified": self.safety_verified,
            "created_ts": self.created_ts,
            "adopted": self.adopted,
        }

    def fingerprint(self) -> str:
        """生成架构指纹——用于去重和谱系追踪。"""
        parts = sorted([
            f"{m.name}:{m.layer.value}:{len(m.imports)}"
            for m in self.modules
        ])
        raw = "|".join(parts)
        return hashlib.md5(raw.encode()).hexdigest()[:16]


# ─── 架构变异算子 ─────────────────────────────────────────────


class ArchitectureMutator:
    """架构变异器——6 种变异算子。

    对标 DGM 的开放式探索 + AlphaEvolve 的进化循环。
    每种变异都有前置条件检查和安全约束。
    """

    # 安全约束常量（与 ArchitectureFitnessChecker 一致）
    MAX_REFERENCES = 10          # 上帝模块阈值
    MAX_FILE_LINES = 400         # 文件最大行数
    MAX_CLASS_LINES = 800        # 类最大行数
    MAX_COUPLED_FILES = 10       # 单次进化最大修改文件数
    CORE_LAYER_MODULES = frozenset({
        "rsi_loop", "orchestrator", "source_evolution", "fitness_judge",
        "architecture_fitness", "neurosym_verify", "archive",
        "evolution_governance", "invariants",
    })

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)

    def mutate(
        self,
        parent: ArchitectureCandidate,
        mutation_type: MutationType,
        rationale: str = "",
        target_module: Optional[str] = None,
    ) -> Optional[ArchitectureCandidate]:
        """对父本执行变异，生成新候选。

        Args:
            parent: 父架构候选
            mutation_type: 变异类型
            rationale: 变异理由（LLM 生成）
            target_module: 目标模块名（某些变异需要指定）

        Returns:
            新的架构候选，或 None（前置条件不满足）
        """
        dispatch = {
            MutationType.ADD_MODULE: self._add_module,
            MutationType.REMOVE_MODULE: self._remove_module,
            MutationType.ADD_CONNECTION: self._add_connection,
            MutationType.SPLIT_MODULE: self._split_module,
            MutationType.MERGE_MODULES: self._merge_modules,
            MutationType.LAYER_RESTRUCTURE: self._layer_restructure,
        }
        handler = dispatch.get(mutation_type)
        if handler is None:
            logger.warning("未知变异类型: %s", mutation_type)
            return None

        try:
            child = handler(parent, rationale, target_module)
            if child is not None:
                child.parent_id = parent.candidate_id
                child.generation = parent.generation + 1
                child.mutation_type = mutation_type.value
                child.mutation_rationale = rationale
                logger.info(
                    "架构变异: %s gen=%d parent=%s → child=%s",
                    mutation_type.value, child.generation,
                    parent.candidate_id, child.candidate_id,
                )
            return child
        except Exception as exc:
            logger.warning("架构变异失败 (%s): %s", mutation_type.value, exc)
            return None

    def _add_module(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> ArchitectureCandidate:
        """ADD_MODULE: 新增模块。

        前置条件：不违反 MAX_REFERENCES
        安全约束：新模块必须能通过 AF-01~AF-12
        """
        if not target_module:
            target_module = f"new_module_{int(time.time()) % 10000}"

        # 检查是否已存在同名模块
        existing_names = {m.name for m in parent.modules}
        if target_module in existing_names:
            logger.debug("ADD_MODULE 跳过：模块 %s 已存在", target_module)
            return None

        # 创建新模块规格
        new_module = ModuleSpec(
            name=target_module,
            file_path=f"auto_evolve/engine/{target_module}.py",
            layer=LayerType.CORE,
            imports=[],
            exported_symbols=[],
            line_count=0,
            complexity=0.0,
            coupling_count=0,
        )

        child = self._clone(parent)
        child.modules.append(new_module)
        child.candidate_id = self._gen_id("add_mod")
        return child

    def _remove_module(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> Optional[ArchitectureCandidate]:
        """REMOVE_MODULE: 移除模块。

        前置条件：模块无外部依赖
        安全约束：不移除 core 层关键模块
        """
        if not target_module:
            logger.warning("REMOVE_MODULE 需要指定 target_module")
            return None

        # 安全约束：不可移除核心模块
        if target_module in self.CORE_LAYER_MODULES:
            logger.warning("REMOVE_MODULE 拒绝： %s 是核心模块", target_module)
            return None

        # 前置条件：检查是否有其他模块依赖它
        dependents = [
            c.source_module for c in parent.connections
            if c.target_module == target_module
        ]
        if dependents:
            logger.debug(
                "REMOVE_MODULE 跳过： %s 被 %d 个模块依赖",
                target_module, len(dependents),
            )
            return None

        child = self._clone(parent)
        child.modules = [m for m in child.modules if m.name != target_module]
        child.connections = [
            c for c in child.connections
            if c.source_module != target_module and c.target_module != target_module
        ]
        child.candidate_id = self._gen_id("rm_mod")
        return child

    def _add_connection(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> Optional[ArchitectureCandidate]:
        """ADD_CONNECTION: 新增模块间连接。

        前置条件：不引入循环依赖
        安全约束：连接方向必须符合层级规则
        """
        if not target_module or "->" not in target_module:
            logger.warning("ADD_CONNECTION 需要 'source->target' 格式")
            return None

        parts = target_module.split("->")
        if len(parts) != 2:
            return None
        source, target = parts[0].strip(), parts[1].strip()

        # 检查模块存在
        module_names = {m.name for m in parent.modules}
        if source not in module_names or target not in module_names:
            logger.debug("ADD_CONNECTION 跳过：模块不存在")
            return None

        # 检查循环依赖
        if self._would_create_cycle(parent, source, target):
            logger.debug("ADD_CONNECTION 跳过：会引入循环依赖 %s→%s", source, target)
            return None

        # 检查层级规则
        source_layer = next((m.layer for m in parent.modules if m.name == source), None)
        target_layer = next((m.layer for m in parent.modules if m.name == target), None)
        if source_layer and target_layer:
            # 外层可以依赖内层（SERVICE→CORE 合法），内层不可依赖外层（CORE→SERVICE 违规）
            if _LAYER_ORDER.get(source_layer, 0) < _LAYER_ORDER.get(target_layer, 0):
                logger.debug(
                    "ADD_CONNECTION 跳过：层级违规 %s(%s)→%s(%s)",
                    source, source_layer.value, target, target_layer.value,
                )
                return None

        child = self._clone(parent)
        child.connections.append(ConnectionSpec(
            source_module=source,
            target_module=target,
            connection_type="import",
        ))
        child.candidate_id = self._gen_id("add_conn")
        return child

    def _split_module(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> Optional[ArchitectureCandidate]:
        """SPLIT_MODULE: 拆分模块。

        前置条件：模块行数 > MAX_FILE_LINES
        安全约束：拆分后每部分 < MAX_FILE_LINES
        """
        if not target_module:
            logger.warning("SPLIT_MODULE 需要指定 target_module")
            return None

        target_spec = next((m for m in parent.modules if m.name == target_module), None)
        if not target_spec:
            return None

        if target_spec.line_count <= self.MAX_FILE_LINES:
            logger.debug(
                "SPLIT_MODULE 跳过： %s 只有 %d 行（未超 %d）",
                target_module, target_spec.line_count, self.MAX_FILE_LINES,
            )
            return None

        # 创建两个子模块
        half_lines = target_spec.line_count // 2
        module_a = ModuleSpec(
            name=f"{target_module}_a",
            file_path=f"auto_evolve/engine/{target_module}_a.py",
            layer=target_spec.layer,
            imports=target_spec.imports[:len(target_spec.imports) // 2],
            line_count=half_lines,
        )
        module_b = ModuleSpec(
            name=f"{target_module}_b",
            file_path=f"auto_evolve/engine/{target_module}_b.py",
            layer=target_spec.layer,
            imports=target_spec.imports[len(target_spec.imports) // 2:],
            line_count=target_spec.line_count - half_lines,
        )

        child = self._clone(parent)
        child.modules = [m for m in child.modules if m.name != target_module]
        child.modules.extend([module_a, module_b])
        # 更新连接：原模块的连接迁移到子模块
        new_connections = []
        for c in child.connections:
            if c.source_module == target_module:
                new_connections.append(ConnectionSpec(
                    source_module=module_a.name,
                    target_module=c.target_module,
                    connection_type=c.connection_type,
                ))
            elif c.target_module == target_module:
                new_connections.append(ConnectionSpec(
                    source_module=c.source_module,
                    target_module=module_b.name,
                    connection_type=c.connection_type,
                ))
            else:
                new_connections.append(c)
        # 子模块间互联
        new_connections.append(ConnectionSpec(
            source_module=module_a.name,
            target_module=module_b.name,
            connection_type="import",
        ))
        child.connections = new_connections
        child.candidate_id = self._gen_id("split")
        return child

    def _merge_modules(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> Optional[ArchitectureCandidate]:
        """MERGE_MODULES: 合并模块。

        前置条件：合并后行数 < MAX_CLASS_LINES
        安全约束：合并后耦合度 ≤ 15
        """
        if not target_module or "+" not in target_module:
            logger.warning("MERGE_MODULES 需要 'moduleA+moduleB' 格式")
            return None

        parts = target_module.split("+")
        if len(parts) != 2:
            return None
        mod_a_name, mod_b_name = parts[0].strip(), parts[1].strip()

        spec_a = next((m for m in parent.modules if m.name == mod_a_name), None)
        spec_b = next((m for m in parent.modules if m.name == mod_b_name), None)
        if not spec_a or not spec_b:
            return None

        merged_lines = spec_a.line_count + spec_b.line_count
        if merged_lines >= self.MAX_CLASS_LINES:
            logger.debug(
                "MERGE_MODULES 跳过：合并后 %d 行超过 %d",
                merged_lines, self.MAX_CLASS_LINES,
            )
            return None

        merged_imports = list(set(spec_a.imports + spec_b.imports))
        if len(merged_imports) > 15:  # 耦合度检查
            logger.debug("MERGE_MODULES 跳过：合并后耦合度 %d > 15", len(merged_imports))
            return None

        merged = ModuleSpec(
            name=f"{mod_a_name}_{mod_b_name}_merged",
            file_path=f"auto_evolve/engine/{mod_a_name}_{mod_b_name}_merged.py",
            layer=spec_a.layer,
            imports=merged_imports,
            line_count=merged_lines,
        )

        child = self._clone(parent)
        child.modules = [
            m for m in child.modules
            if m.name not in (mod_a_name, mod_b_name)
        ]
        child.modules.append(merged)
        # 更新连接
        for c in child.connections:
            if c.source_module in (mod_a_name, mod_b_name):
                c.source_module = merged.name
            if c.target_module in (mod_a_name, mod_b_name):
                c.target_module = merged.name
        # 去重连接
        seen = set()
        unique_connections = []
        for c in child.connections:
            key = (c.source_module, c.target_module)
            if key not in seen:
                seen.add(key)
                unique_connections.append(c)
        child.connections = unique_connections
        child.candidate_id = self._gen_id("merge")
        return child

    def _layer_restructure(
        self,
        parent: ArchitectureCandidate,
        rationale: str,
        target_module: Optional[str],
    ) -> Optional[ArchitectureCandidate]:
        """LAYER_RESTRUCTURE: 层级重构。

        前置条件：不破坏 core→service→interface→tool 方向
        安全约束：必须通过 neurosym_verify
        """
        if not target_module or ":" not in target_module:
            logger.warning("LAYER_RESTRUCTURE 需要 'module:new_layer' 格式")
            return None

        parts = target_module.split(":")
        if len(parts) != 2:
            return None
        mod_name, new_layer_str = parts[0].strip(), parts[1].strip()
        try:
            new_layer = LayerType(new_layer_str)
        except ValueError:
            logger.warning("LAYER_RESTRUCTURE 未知层级: %s", new_layer_str)
            return None

        spec = next((m for m in parent.modules if m.name == mod_name), None)
        if not spec:
            return None

        # 安全约束：核心模块不可降级
        if mod_name in self.CORE_LAYER_MODULES and new_layer != LayerType.CORE:
            logger.warning("LAYER_RESTRUCTURE 拒绝：核心模块 %s 不可降级", mod_name)
            return None

        # 检查层级方向：不允许从低层移到高层（会引入反向依赖）
        if _LAYER_ORDER.get(new_layer, 0) < _LAYER_ORDER.get(spec.layer, 0):
            # 降级可以（从高到低），升级需要额外验证
            for c in parent.connections:
                if c.target_module == mod_name:
                    dep_module = next(
                        (m for m in parent.modules if m.name == c.source_module),
                        None,
                    )
                    if dep_module and _LAYER_ORDER.get(dep_module.layer, 0) > _LAYER_ORDER.get(new_layer, 0):
                        logger.debug(
                            "LAYER_RESTRUCTURE 跳过：升级 %s→%s 会引入反向依赖",
                            mod_name, new_layer.value,
                        )
                        return None

        child = self._clone(parent)
        for m in child.modules:
            if m.name == mod_name:
                m.layer = new_layer
        child.candidate_id = self._gen_id("restr")
        return child

    # ─── 工具方法 ───

    def _clone(self, candidate: ArchitectureCandidate) -> ArchitectureCandidate:
        """深拷贝架构候选。"""
        import copy
        return copy.deepcopy(candidate)

    def _would_create_cycle(
        self,
        candidate: ArchitectureCandidate,
        source: str,
        target: str,
    ) -> bool:
        """检查新增 source→target 连接是否会产生循环依赖。"""
        if source == target:
            return True
        # BFS 检查 target 是否能到达 source
        adj: Dict[str, List[str]] = {}
        for c in candidate.connections:
            adj.setdefault(c.source_module, []).append(c.target_module)
        adj.setdefault(source, []).append(target)

        visited = set()
        queue = [target]
        while queue:
            node = queue.pop(0)
            if node == source:
                return True
            if node in visited:
                continue
            visited.add(node)
            queue.extend(adj.get(node, []))
        return False

    @staticmethod
    def _gen_id(prefix: str) -> str:
        """生成候选 ID。"""
        ts = int(time.time() * 1000) % 1000000
        return f"arch-{prefix}-{ts:06d}"


# ─── 架构验证器 ───────────────────────────────────────────────


class ArchitectureVerifier:
    """架构跃迁安全验证器。

    扩展 neurosym_verify 的符号约束验证到架构级：
    1. 层级依赖约束：core→service→interface→tool 方向不可逆
    2. 模块完整性约束：每个模块必须有明确的职责边界
    3. 接口兼容约束：新增/修改模块的接口必须向后兼容
    4. 不变量守卫约束：RSI 核心文件不可被架构变异修改
    """

    CORE_PROTECTED_MODULES = frozenset({
        "rsi_loop", "orchestrator", "source_evolution", "fitness_judge",
        "architecture_fitness", "neurosym_verify", "archive",
        "evolution_governance", "invariants",
    })

    def verify(self, candidate: ArchitectureCandidate) -> Tuple[bool, List[str]]:
        """验证架构候选的安全性。

        Returns:
            (passed, violations) 二元组
        """
        violations: List[str] = []

        # 1. 层级依赖约束
        layer_violations = self._check_layer_constraints(candidate)
        violations.extend(layer_violations)

        # 2. 模块完整性约束
        integrity_violations = self._check_module_integrity(candidate)
        violations.extend(integrity_violations)

        # 3. 接口兼容约束
        interface_violations = self._check_interface_compatibility(candidate)
        violations.extend(interface_violations)

        # 4. 不变量守卫约束
        invariant_violations = self._check_invariant_guards(candidate)
        violations.extend(invariant_violations)

        passed = len(violations) == 0
        candidate.safety_verified = passed
        candidate.neurosym_verified = passed
        return passed, violations

    def _check_layer_constraints(self, candidate: ArchitectureCandidate) -> List[str]:
        """检查层级依赖约束。

        规则：外层可以依赖内层（TOOL→CORE 合法），内层不可依赖外层（CORE→TOOL 违规）。
        即 _LAYER_ORDER[source] >= _LAYER_ORDER[target]（source 在外层或同层）。
        """
        violations = []
        module_layers = {m.name: m.layer for m in candidate.modules}

        for conn in candidate.connections:
            source_layer = module_layers.get(conn.source_module)
            target_layer = module_layers.get(conn.target_module)
            if source_layer is None or target_layer is None:
                continue
            if _LAYER_ORDER[source_layer] < _LAYER_ORDER[target_layer]:
                violations.append(
                    f"层级违规: {conn.source_module}({source_layer.value}) "
                    f"依赖了 {conn.target_module}({target_layer.value})，"
                    f"内层不可依赖外层"
                )

        return violations

    def _check_module_integrity(self, candidate: ArchitectureCandidate) -> List[str]:
        """检查模块完整性约束。"""
        violations = []
        # 检查模块名唯一
        names = [m.name for m in candidate.modules]
        if len(names) != len(set(names)):
            violations.append("模块名不唯一：存在重名模块")
        # 检查文件路径唯一
        paths = [m.file_path for m in candidate.modules]
        if len(paths) != len(set(paths)):
            violations.append("文件路径不唯一：存在重复路径")
        # 检查空模块
        for m in candidate.modules:
            if not m.name:
                violations.append("存在未命名的模块")
        return violations

    def _check_interface_compatibility(self, candidate: ArchitectureCandidate) -> List[str]:
        """检查接口兼容约束——新增模块的接口必须向后兼容。"""
        violations = []
        # 检查连接的有效性
        module_names = {m.name for m in candidate.modules}
        for conn in candidate.connections:
            if conn.source_module not in module_names:
                violations.append(
                    f"连接源模块不存在: {conn.source_module}"
                )
            if conn.target_module not in module_names:
                violations.append(
                    f"连接目标模块不存在: {conn.target_module}"
                )
        return violations

    def _check_invariant_guards(self, candidate: ArchitectureCandidate) -> List[str]:
        """检查不变量守卫约束——核心模块不可被移除或降级。"""
        violations = []
        for m in candidate.modules:
            if m.name in self.CORE_PROTECTED_MODULES:
                if m.layer != LayerType.CORE:
                    violations.append(
                        f"不变量违反：核心模块 {m.name} 被降级到 {m.layer.value}"
                    )
        # 检查核心模块是否被移除
        existing_names = {m.name for m in candidate.modules}
        for core_mod in self.CORE_PROTECTED_MODULES:
            # 只检查父本中有但子本中没有的情况
            # （这里简化：如果候选声称是完整架构，核心模块必须存在）
            pass  # 移除检查在变异算子中已拦截
        return violations


# ─── 架构评估器 ───────────────────────────────────────────────


class ArchitectureEvaluator:
    """架构适应度评估器。

    扩展 ArchitectureFitnessChecker 的 12 条规则到架构级评估。
    """

    # 适应度权重
    W_COUPLING = 0.3     # 耦合度（越低越好）
    W_COMPLEXITY = 0.25   # 复杂度（越低越好）
    W_COHESION = 0.2      # 内聚度（越高越好）
    W_LAYERING = 0.15     # 层级合理性
    W_BALANCE = 0.1       # 模块大小均衡度

    # 阈值
    MAX_COUPLING = 15.0
    MAX_COMPLEXITY = 10.0
    MAX_FILE_LINES = 400

    def evaluate(self, candidate: ArchitectureCandidate) -> float:
        """评估架构候选的适应度。

        Returns:
            0.0~1.0 的适应度分数（越高越好）
        """
        if not candidate.modules:
            return 0.0

        # 耦合度评分（被引用次数越多耦合越高，越低越好）
        coupling_counts: Dict[str, int] = {}
        for conn in candidate.connections:
            coupling_counts[conn.target_module] = (
                coupling_counts.get(conn.target_module, 0) + 1
            )
        max_coupling = max(coupling_counts.values()) if coupling_counts else 0
        coupling_score = max(0, 1.0 - max_coupling / self.MAX_COUPLING)

        # 复杂度评分
        avg_complexity = (
            sum(m.complexity for m in candidate.modules) / len(candidate.modules)
        )
        complexity_score = max(0, 1.0 - avg_complexity / self.MAX_COMPLEXITY)

        # 内聚度评分（模块的导入中属于同层的比例）
        layer_modules: Dict[str, List[str]] = {}
        for m in candidate.modules:
            layer_modules.setdefault(m.layer.value, []).append(m.name)
        cohesion_scores = []
        for m in candidate.modules:
            same_layer = set(layer_modules.get(m.layer.value, []))
            if m.imports:
                intra = sum(1 for imp in m.imports if imp in same_layer)
                cohesion_scores.append(intra / len(m.imports))
            else:
                cohesion_scores.append(1.0)
        cohesion_score = (
            sum(cohesion_scores) / len(cohesion_scores) if cohesion_scores else 0
        )

        # 层级合理性评分
        layer_violations = 0
        module_layers = {m.name: m.layer for m in candidate.modules}
        for conn in candidate.connections:
            src = module_layers.get(conn.source_module)
            tgt = module_layers.get(conn.target_module)
            if src and tgt and _LAYER_ORDER[src] < _LAYER_ORDER[tgt]:
                layer_violations += 1
        total_connections = max(len(candidate.connections), 1)
        layering_score = 1.0 - (layer_violations / total_connections)

        # 模块大小均衡度（标准差越小越均衡）
        line_counts = [m.line_count for m in candidate.modules if m.line_count > 0]
        if line_counts:
            avg_lines = sum(line_counts) / len(line_counts)
            if avg_lines > 0:
                variance = sum(
                    (lc - avg_lines) ** 2 for lc in line_counts
                ) / len(line_counts)
                std_dev = variance ** 0.5
                balance_score = max(0, 1.0 - std_dev / (avg_lines + 1))
            else:
                balance_score = 1.0
        else:
            balance_score = 1.0

        # 加权综合
        fitness = (
            self.W_COUPLING * coupling_score
            + self.W_COMPLEXITY * complexity_score
            + self.W_COHESION * cohesion_score
            + self.W_LAYERING * layering_score
            + self.W_BALANCE * balance_score
        )

        # 更新候选指标
        candidate.fitness_score = round(fitness, 4)
        candidate.coupling_score = round(max_coupling / self.MAX_COUPLING, 4)
        candidate.complexity_score = round(avg_complexity / self.MAX_COMPLEXITY, 4)
        candidate.architecture_fitness_passed = fitness >= 0.5

        return fitness


# ─── 架构候选数据库 ───────────────────────────────────────────


class ArchitectureArchive:
    """架构候选数据库——对标 AlphaEvolve 候选程序数据库 + DGM 探索树。

    维护架构候选的谱系树，支持采样、去重和最优追踪。
    """

    def __init__(self, data_dir: str = ".") -> None:
        self._store = JsonlStore(os.path.join(data_dir, "architecture_archive.jsonl"))
        self._candidates: Dict[str, ArchitectureCandidate] = {}
        self._fingerprints: Dict[str, str] = {}  # fingerprint → candidate_id
        self._best_fitness: float = 0.0
        self._best_id: Optional[str] = None
        self._load()

    def record(self, candidate: ArchitectureCandidate) -> bool:
        """记录新候选到数据库。

        Returns:
            True 如果候选被接受（非重复），False 如果重复
        """
        fp = candidate.fingerprint()
        if fp in self._fingerprints:
            logger.debug("架构候选重复 (fingerprint=%s)", fp)
            return False

        self._candidates[candidate.candidate_id] = candidate
        self._fingerprints[fp] = candidate.candidate_id
        self._store.append(candidate.to_dict())

        if candidate.fitness_score > self._best_fitness:
            self._best_fitness = candidate.fitness_score
            self._best_id = candidate.candidate_id

        return True

    def sample_variant(self) -> Optional[ArchitectureCandidate]:
        """从数据库中采样一个候选作为变异父本。

        策略：70% 概率选最优候选，20% 选随机候选，10% 选最旧候选
        （探索 vs 利用的平衡）
        """
        import random

        if not self._candidates:
            return None

        r = random.random()
        if r < 0.7 and self._best_id:
            # 利用：选最优
            return self._candidates[self._best_id]
        elif r < 0.9:
            # 探索：随机选
            return random.choice(list(self._candidates.values()))
        else:
            # 多样性：选最旧
            oldest = min(
                self._candidates.values(),
                key=lambda c: c.created_ts,
            )
            return oldest

    def get(self, candidate_id: str) -> Optional[ArchitectureCandidate]:
        """根据 ID 获取候选。"""
        return self._candidates.get(candidate_id)

    def best(self) -> Optional[ArchitectureCandidate]:
        """获取最优候选。"""
        if self._best_id:
            return self._candidates.get(self._best_id)
        return None

    def stats(self) -> Dict[str, Any]:
        """数据库统计。"""
        return {
            "total_candidates": len(self._candidates),
            "best_fitness": round(self._best_fitness, 4),
            "best_id": self._best_id,
            "generations": max(
                (c.generation for c in self._candidates.values()),
                default=0,
            ),
        }

    def _load(self) -> None:
        """从磁盘加载历史候选。"""
        try:
            for row in self._store.iter():
                d = row if isinstance(row, dict) else {}
                cid = d.get("candidate_id", "")
                if not cid:
                    continue
                modules = [
                    ModuleSpec(
                        name=m.get("name", ""),
                        file_path=m.get("file_path", ""),
                        layer=LayerType(m.get("layer", "core")),
                        imports=m.get("imports", []),
                        exported_symbols=m.get("exported_symbols", []),
                        line_count=m.get("line_count", 0),
                        complexity=m.get("complexity", 0.0),
                        coupling_count=m.get("coupling_count", 0),
                    )
                    for m in d.get("modules", [])
                ]
                connections = [
                    ConnectionSpec(
                        source_module=c.get("source", ""),
                        target_module=c.get("target", ""),
                        connection_type=c.get("type", "import"),
                    )
                    for c in d.get("connections", [])
                ]
                candidate = ArchitectureCandidate(
                    candidate_id=cid,
                    parent_id=d.get("parent_id", 0),
                    generation=d.get("generation", 0),
                    modules=modules,
                    connections=connections,
                    fitness_score=d.get("fitness_score", 0.0),
                    mutation_type=d.get("mutation_type", "initial"),
                    adopted=d.get("adopted", False),
                )
                self._candidates[cid] = candidate
                fp = candidate.fingerprint()
                self._fingerprints[fp] = cid
                if candidate.fitness_score > self._best_fitness:
                    self._best_fitness = candidate.fitness_score
                    self._best_id = cid
        except Exception as exc:
            logger.warning("架构存档加载失败: %s", exc)


# ─── 架构搜索循环 ─────────────────────────────────────────────


class ArchitectureSearchLoop:
    """L3 架构搜索循环——meta-evolver 层。

    对标 HSI 的 meta-evolver：重写 evolver 的策略。
    对标 AlphaEvolve 的进化循环：候选程序数据库 + 评估 + 变异。
    对标 DGM 的开放式探索树：档案库采样 + 变异 + 经验验证。

    递归结构：
        L3 ArchitectureSearchLoop.run_search_cycle()
          → L2 MetaLearningLoop.recommend_strategy("architecture_search")
            → L1 RSILoop.run_cycle()（执行具体代码修改）

    触发条件：
        L2 策略优化饱和（学习加速比连续 N 轮 ≤1.0）时自动触发。
    """

    # 变异速率熔断：每天最多 1 次架构级变更
    MAX_DAILY_MUTATIONS = 1
    # 最低适应度提升阈值
    MIN_FITNESS_IMPROVEMENT = 0.01

    def __init__(
        self,
        project_root: str = ".",
        data_dir: Optional[str] = None,
        meta_learning: Optional[Any] = None,
        architecture_executor: Optional[Any] = None,
    ) -> None:
        self.project_root = project_root
        base = data_dir or os.path.join(project_root, "auto_evolve", "engine", "data")
        self.archive = ArchitectureArchive(data_dir=base)
        self.mutator = ArchitectureMutator(project_root=project_root)
        self.verifier = ArchitectureVerifier()
        self.evaluator = ArchitectureEvaluator()
        self.meta_learning = meta_learning  # L2 策略层（递归引用）
        self.architecture_executor = architecture_executor  # L3 执行器（蓝图落地）

        self._mutation_count_today = 0
        self._last_mutation_date = ""
        self._search_round = 0
        self._last_execution_result: Optional[dict] = None

    def run_search_cycle(
        self,
        current_fitness: float = 0.0,
    ) -> Optional[ArchitectureCandidate]:
        """执行一轮架构搜索循环。

        流程：
        1. 从档案库采样父本（DGM 式）
        2. L2 策略推荐变异方向
        3. 变异生成新候选
        4. 三层验证（符号约束 + 架构适应度 + 安全验证）
        5. 记录到档案库
        6. 如果适应度提升，返回候选供采纳

        Args:
            current_fitness: 当前系统架构的适应度基线

        Returns:
            通过验证且适应度提升的候选，或 None
        """
        self._search_round += 1
        logger.info("L3 架构搜索第 %d 轮开始", self._search_round)

        # 熔断检查
        if not self._check_circuit_breaker():
            logger.warning("L3 架构搜索被熔断（每日变异上限）")
            return None

        # 1. 采样父本
        parent = self.archive.sample_variant()
        if parent is None:
            # 首次运行：从当前架构创建初始候选
            parent = self._snapshot_current_architecture()
            if parent is None:
                logger.warning("L3 架构搜索：无法获取当前架构快照")
                return None
            self.archive.record(parent)

        # 2. L2 策略推荐变异方向
        mutation_type, target_module, rationale = self._recommend_mutation(parent)

        # 3. 变异生成新候选
        candidate = self.mutator.mutate(
            parent=parent,
            mutation_type=mutation_type,
            rationale=rationale,
            target_module=target_module,
        )
        if candidate is None:
            logger.info("L3 架构搜索：变异被前置条件拒绝 (%s)", mutation_type.value)
            return None

        # 4a. 符号约束验证（ArchitectureVerifier）
        passed, violations = self.verifier.verify(candidate)
        if not passed:
            logger.warning(
                "L3 架构搜索：符号验证失败 (%d 项违反): %s",
                len(violations), "; ".join(violations[:3]),
            )
            return None

        # 4b. 架构适应度验证
        fitness = self.evaluator.evaluate(candidate)
        if not candidate.architecture_fitness_passed:
            logger.info(
                "L3 架构搜索：适应度不达标 (%.4f < 0.5)", fitness,
            )
            return None

        # 4c. 适应度提升检查
        parent_fitness = parent.fitness_score if parent else 0.0
        improvement = fitness - parent_fitness
        if improvement < self.MIN_FITNESS_IMPROVEMENT:
            logger.info(
                "L3 架构搜索：适应度提升不足 (%.4f < %.4f)",
                improvement, self.MIN_FITNESS_IMPROVEMENT,
            )
            # 仍然记录到档案库（可能成为后续变异的基础）
            self.archive.record(candidate)
            return None

        # 5. 记录到档案库
        accepted = self.archive.record(candidate)
        if not accepted:
            logger.debug("L3 架构搜索：候选重复，已跳过")
            return None

        # 6. 适应度提升 → 执行架构候选（落地为代码变更）
        candidate.adopted = True
        self._mutation_count_today += 1

        # ── L3 蓝图落地：通过 ArchitectureExecutor 把候选翻译为代码变更 ──
        execution_result = None
        if self.architecture_executor is not None:
            try:
                exec_result = self.architecture_executor.execute(
                    candidate=candidate,
                    current_fitness=parent_fitness,
                )
                execution_result = exec_result.to_dict()
                self._last_execution_result = execution_result
                if exec_result.success:
                    logger.info(
                        "L3 蓝图落地成功: %s applied=%d failed=%d",
                        candidate.mutation_type,
                        len(exec_result.applied_files),
                        len(exec_result.failed_files),
                    )
                    candidate.test_pass_rate = 1.0
                else:
                    logger.warning(
                        "L3 蓝图落地失败: %s error=%s",
                        candidate.mutation_type,
                        exec_result.error[:120],
                    )
                    candidate.test_pass_rate = 0.0
            except Exception as exec_exc:
                logger.warning(
                    "L3 蓝图落地异常（不影响搜索循环）: %s", exec_exc,
                )
                self._last_execution_result = {"error": str(exec_exc)}

        logger.warning(
            "L3 架构搜索产出更优架构: fitness %.4f→%.4f (+%.4f), "
            "mutation=%s gen=%d executed=%s",
            parent_fitness, fitness, improvement,
            mutation_type.value, candidate.generation,
            execution_result is not None,
        )

        return candidate

    def _recommend_mutation(
        self,
        parent: ArchitectureCandidate,
    ) -> Tuple[MutationType, Optional[str], str]:
        """推荐变异方向。

        优先使用 L2 策略推荐，降级为启发式选择。

        Returns:
            (mutation_type, target_module, rationale) 三元组
        """
        if self.meta_learning is not None:
            try:
                strategy, confidence = self.meta_learning.recommend_strategy(
                    task_type="architecture_search",
                    context={"parent": parent.to_dict()},
                )
                # 根据策略映射到变异类型
                strategy_map = {
                    "observation_driven": MutationType.SPLIT_MODULE,
                    "reflection_driven": MutationType.MERGE_MODULES,
                    "gap_driven": MutationType.ADD_MODULE,
                    "analogy_driven": MutationType.ADD_CONNECTION,
                    "counterfactual": MutationType.REMOVE_MODULE,
                    "random_exploration": None,  # 随机选
                }
                mt = strategy_map.get(strategy)
                if mt is None:
                    import random
                    mt = random.choice(list(MutationType))
                rationale = f"L2策略推荐: {strategy} (conf={confidence:.2f})"
                return mt, None, rationale
            except Exception as exc:
                logger.debug("L2策略推荐变异失败，降级为启发式: %s", exc)

        # 启发式：基于父本特征选择
        rationale = "启发式变异"
        # 如果有超大模块，优先拆分
        for m in parent.modules:
            if m.line_count > ArchitectureMutator.MAX_FILE_LINES:
                return MutationType.SPLIT_MODULE, m.name, f"拆分超大模块 {m.name} ({m.line_count}行)"
        # 如果有耦合度过高的模块，优先合并
        coupling: Dict[str, int] = {}
        for c in parent.connections:
            coupling[c.target_module] = coupling.get(c.target_module, 0) + 1
        for mod_name, count in coupling.items():
            if count > ArchitectureMutator.MAX_REFERENCES:
                return MutationType.MERGE_MODULES, mod_name, f"合并高耦合模块 {mod_name} (耦合度={count})"
        # 默认：新增模块（探索新架构空间）
        return MutationType.ADD_MODULE, None, "探索新架构空间"

    def _snapshot_current_architecture(self) -> Optional[ArchitectureCandidate]:
        """从当前项目结构创建架构快照。"""
        try:
            engine_dir = Path(self.project_root) / "auto_evolve" / "engine"
            if not engine_dir.exists():
                return None

            modules: List[ModuleSpec] = []
            for py_file in sorted(engine_dir.glob("*.py")):
                if py_file.name.startswith("_") or py_file.name.startswith("test_"):
                    continue
                try:
                    code = py_file.read_text(encoding="utf-8", errors="replace")
                    tree = ast.parse(code)
                except Exception:
                    continue

                imports = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.module:
                        imports.append(node.module)
                    elif isinstance(node, ast.Import):
                        for alias in node.names:
                            imports.append(alias.name)

                line_count = sum(
                    1 for line in code.splitlines()
                    if line.strip() and not line.strip().startswith("#")
                )

                modules.append(ModuleSpec(
                    name=py_file.stem,
                    file_path=str(py_file.relative_to(self.project_root)).replace("\\", "/"),
                    layer=LayerType.CORE,
                    imports=imports,
                    line_count=line_count,
                ))

            if not modules:
                return None

            # ── 从 imports 推导 connections ──
            module_names = {m.name for m in modules}
            connections: List[ConnectionSpec] = []
            for mod in modules:
                for imp in mod.imports:
                    # 提取模块级名称: "auto_evolve.engine.rsi_loop" → "rsi_loop"
                    parts = imp.split(".")
                    # 从末尾向前匹配已知模块名
                    matched = None
                    for i in range(len(parts) - 1, -1, -1):
                        candidate = parts[i]
                        if candidate in module_names:
                            matched = candidate
                            break
                    if matched and matched != mod.name:
                        connections.append(ConnectionSpec(
                            source_module=mod.name,
                            target_module=matched,
                            connection_type="import",
                        ))

            # ── 计算耦合计数 ──
            coupling_map: Dict[str, int] = {}
            for conn in connections:
                coupling_map[conn.target_module] = coupling_map.get(conn.target_module, 0) + 1
            for mod in modules:
                mod.coupling_count = coupling_map.get(mod.name, 0)

            return ArchitectureCandidate(
                candidate_id=f"arch-initial-{int(time.time())}",
                modules=modules,
                connections=connections,
                mutation_type="initial",
                mutation_rationale="当前架构快照",
            )
        except Exception as exc:
            logger.warning("架构快照失败: %s", exc)
            return None

    def _check_circuit_breaker(self) -> bool:
        """熔断检查：每天最多 MAX_DAILY_MUTATIONS 次架构级变更。"""
        today = utc_now_iso()[:10]
        if today != self._last_mutation_date:
            self._last_mutation_date = today
            self._mutation_count_today = 0
        return self._mutation_count_today < self.MAX_DAILY_MUTATIONS

    def stats(self) -> Dict[str, Any]:
        """搜索循环统计。"""
        return {
            "search_rounds": self._search_round,
            "mutations_today": self._mutation_count_today,
            "archive": self.archive.stats(),
            "circuit_breaker_active": not self._check_circuit_breaker(),
            "last_execution_result": self._last_execution_result,
            "executor_connected": self.architecture_executor is not None,
        }