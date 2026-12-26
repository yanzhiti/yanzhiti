# -*- coding: utf-8 -*-
"""模块化技能重组 — 原子化技能库 + 动态编排引擎。

核心理念：N个原子技能 → 2^N种潜在能力（组合爆炸）。
不是线性增加技能，而是通过组合产生指数级能力增长。

关键组件：
1. SkillAtom: 原子技能——最小不可分解的能力单元
2. SkillComposer: 技能编排器——动态组合原子技能
3. SkillLibrary: 技能库——存储和检索原子技能
4. SkillEvolution: 技能进化——发现新原子+淘汰低效原子

灵感来源：
- Modular Neural Networks(2025): 模块化神经网络
- Skill Discovery via Diversity(2026): 多样性驱动的技能发现
- Program Synthesis(2026): 程序合成=技能组合
- Evolutionary Skill Trees(2026): 进化技能树

向后兼容：SkillAtoms为可选组件，不影响现有模块。
"""
from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.skill_atoms")


# ─── 数据类 ──────────────────────────────────────────────────


@dataclass
class SkillAtom:
    """原子技能——最小不可分解的能力单元。

    每个原子技能有：
    - id: 唯一标识
    - name: 技能名称
    - domain: 所属领域
    - input_schema: 输入模式描述
    - output_schema: 输出模式描述
    - dependencies: 依赖的其他原子技能
    - usage_count: 使用次数
    - success_rate: 成功率
    - complexity: 复杂度 [0, 1]
    - created_at: 创建时间
    - timeout: 外部服务调用超时秒数，默认10s
    - max_retries: 指数退避重试最大次数，默认3次
    - retry_base_delay: 重试基础延迟秒数，用于指数退避带抖动
    - circuit_breaker_threshold: 熔断器失败阈值，默认5
    - circuit_breaker_recovery_timeout: 熔断器恢复超时秒数，默认30s
    - fallback_source: 备用数据源标识，用于兜底逻辑
    - health_check_enabled: 是否启用调用前健康检查预探测
    """
    id: str
    name: str
    domain: str = "general"
    input_schema: str = ""
    output_schema: str = ""
    dependencies: List[str] = field(default_factory=list)
    usage_count: int = 0
    success_rate: float = 0.0
    complexity: float = 0.5
    created_at: str = field(default_factory=utc_now_iso)
    timeout: float = 10.0
    max_retries: int = 3
    retry_base_delay: float = 1.0
    circuit_breaker_threshold: int = 5
    circuit_breaker_recovery_timeout: float = 30.0
    fallback_source: str = ""
    health_check_enabled: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "domain": self.domain,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "dependencies": self.dependencies,
            "usage_count": self.usage_count,
            "success_rate": self.success_rate,
            "complexity": self.complexity,
            "created_at": self.created_at,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "retry_base_delay": self.retry_base_delay,
            "circuit_breaker_threshold": self.circuit_breaker_threshold,
            "circuit_breaker_recovery_timeout": self.circuit_breaker_recovery_timeout,
            "fallback_source": self.fallback_source,
            "health_check_enabled": self.health_check_enabled,
        }


@dataclass
class ComposedSkill:
    """组合技能——由多个原子技能动态编排而成。"""
    id: str
    name: str
    atom_ids: List[str]                  # 组成的原子技能ID
    composition_pattern: str             # 编排模式：sequential/parallel/conditional/iterative
    success_rate: float = 0.0
    usage_count: int = 0
    emergence_score: float = 0.0         # 涌现分数：组合效果是否超出各部分之和
    created_at: str = field(default_factory=utc_now_iso)


@dataclass
class SkillEvolutionReport:
    """技能进化报告。"""
    new_atoms_discovered: int = 0
    atoms_deprecated: int = 0
    compositions_tested: int = 0
    emergence_detected: int = 0
    total_combinations_possible: int = 0
    total_combinations_tested: int = 0
    combination_coverage: float = 0.0    # 已测试组合/可能组合


# ─── SkillLibrary ────────────────────────────────────────────


class SkillLibrary:
    """技能库——存储和检索原子技能。

    支持按领域、依赖、成功率等维度检索。
    """

    def __init__(self, llm_client: Any = None, data_dir: Optional[str] = None):
        self._atoms: Dict[str, SkillAtom] = {}
        self._composed: Dict[str, ComposedSkill] = {}
        self._counter = 0
        self._domain_index: Dict[str, Set[str]] = defaultdict(set)
        self._dependency_index: Dict[str, Set[str]] = defaultdict(set)
        self.llm_client = llm_client

        # 持久化
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "skill_library.jsonl")
            )
        except Exception:
            self._store = None

        # 初始化基础原子技能
        self._init_base_atoms()

    def _init_base_atoms(self) -> None:
        """初始化基础原子技能集。"""
        base_atoms = [
            SkillAtom(id="atom-observe", name="observe", domain="perception",
                      input_schema="raw_data", output_schema="observations",
                      complexity=0.2),
            SkillAtom(id="atom-compare", name="compare", domain="reasoning",
                      input_schema="two_items", output_schema="comparison_result",
                      complexity=0.3),
            SkillAtom(id="atom-abstract", name="abstract", domain="reasoning",
                      input_schema="concrete_instances", output_schema="abstract_pattern",
                      complexity=0.6),
            SkillAtom(id="atom-extrapolate", name="extrapolate", domain="reasoning",
                      input_schema="known_data", output_schema="prediction",
                      complexity=0.7),
            SkillAtom(id="atom-verify", name="verify", domain="validation",
                      input_schema="claim+evidence", output_schema="verification_result",
                      complexity=0.4),
            SkillAtom(id="atom-repair", name="repair", domain="execution",
                      input_schema="broken_item+diagnosis", output_schema="repaired_item",
                      complexity=0.5),
            SkillAtom(id="atom-compose", name="compose", domain="meta",
                      input_schema="two_skills", output_schema="composed_skill",
                      dependencies=["atom-observe", "atom-compare"],
                      complexity=0.8),
            SkillAtom(id="atom-decompose", name="decompose", domain="meta",
                      input_schema="complex_task", output_schema="subtasks",
                      complexity=0.7),
            SkillAtom(id="atom-analogize", name="analogize", domain="reasoning",
                      input_schema="source_domain+target_domain", output_schema="analogy_mapping",
                      complexity=0.6),
            SkillAtom(id="atom-counterfactual", name="counterfactual", domain="reasoning",
                      input_schema="scenario+change", output_schema="counterfactual_outcome",
                      complexity=0.8),
        ]
        for atom in base_atoms:
            self._atoms[atom.id] = atom
            self._domain_index[atom.domain].add(atom.id)
            for dep in atom.dependencies:
                self._dependency_index[dep].add(atom.id)

    def register_atom(self, atom: SkillAtom) -> None:
        """注册新原子技能。"""
        self._atoms[atom.id] = atom
        self._domain_index[atom.domain].add(atom.id)
        for dep in atom.dependencies:
            self._dependency_index[dep].add(atom.id)
        logger.info("注册原子技能: %s (%s)", atom.name, atom.id)

    def get_atom(self, atom_id: str) -> Optional[SkillAtom]:
        return self._atoms.get(atom_id)

    def find_by_domain(self, domain: str) -> List[SkillAtom]:
        return [self._atoms[aid] for aid in self._domain_index.get(domain, set())
                if aid in self._atoms]

    def find_by_dependency(self, atom_id: str) -> List[SkillAtom]:
        return [self._atoms[aid] for aid in self._dependency_index.get(atom_id, set())
                if aid in self._atoms]

    def top_atoms(self, n: int = 10, by: str = "usage_count") -> List[SkillAtom]:
        """返回Top N原子技能。"""
        reverse = True
        atoms = list(self._atoms.values())
        atoms.sort(key=lambda a: getattr(a, by, 0), reverse=reverse)
        return atoms[:n]

    @property
    def atom_count(self) -> int:
        return len(self._atoms)

    @property
    def possible_combinations(self) -> int:
        """2^N - N - 1（排除空集、单元素集、全集合）。"""
        n = self.atom_count
        if n <= 2:
            return 0
        return (2 ** n) - n - 1


# ─── SkillComposer ───────────────────────────────────────────


class SkillComposer:
    """技能编排器——动态组合原子技能。

    编排模式：
    - sequential: A → B → C（顺序执行）
    - parallel: A | B | C（并行执行）
    - conditional: if X then A else B（条件执行）
    - iterative: repeat A until condition（迭代执行）
    """

    def __init__(self, library: SkillLibrary, llm_client: Any = None):
        self.library = library
        self.llm_client = llm_client
        self._composition_counter = 0
        self._composition_history: List[ComposedSkill] = []

    def compose_sequential(
        self, atom_ids: List[str], name: Optional[str] = None,
    ) -> ComposedSkill:
        """顺序组合：A → B → C。"""
        self._composition_counter += 1
        comp = ComposedSkill(
            id=f"comp-{self._composition_counter:04d}",
            name=name or f"sequential_{'_'.join(atom_ids)}",
            atom_ids=atom_ids,
            composition_pattern="sequential",
        )
        self._composition_history.append(comp)
        return comp

    def compose_parallel(
        self, atom_ids: List[str], name: Optional[str] = None,
    ) -> ComposedSkill:
        """并行组合：A | B | C。"""
        self._composition_counter += 1
        comp = ComposedSkill(
            id=f"comp-{self._composition_counter:04d}",
            name=name or f"parallel_{'_'.join(atom_ids)}",
            atom_ids=atom_ids,
            composition_pattern="parallel",
        )
        self._composition_history.append(comp)
        return comp

    def compose_conditional(
        self, condition_atom: str, then_atom: str, else_atom: str,
        name: Optional[str] = None,
    ) -> ComposedSkill:
        """条件组合：if condition then A else B。"""
        self._composition_counter += 1
        comp = ComposedSkill(
            id=f"comp-{self._composition_counter:04d}",
            name=name or f"conditional_{condition_atom}_{then_atom}_{else_atom}",
            atom_ids=[condition_atom, then_atom, else_atom],
            composition_pattern="conditional",
        )
        self._composition_history.append(comp)
        return comp

    async def auto_compose(
        self, task_description: str, max_atoms: int = 3,
    ) -> ComposedSkill:
        """自动编排——根据任务描述自动选择和组合原子技能。"""
        # 候选原子：按领域相关性排序
        candidates = self._select_candidates(task_description)

        if self.llm_client is not None:
            try:
                atom_descriptions = "\n".join(
                    f"- {a.id}: {a.name} ({a.domain}, complexity={a.complexity})"
                    for a in candidates[:10]
                )
                prompt = (
                    f"任务：{task_description}\n\n"
                    f"可用原子技能：\n{atom_descriptions}\n\n"
                    f"选择最多{max_atoms}个原子技能，按执行顺序排列。\n"
                    f"输出格式：atom_id1 → atom_id2 → atom_id3 | 编排模式\n"
                )
                resp = await self.llm_client.chat(prompt)
                return self._parse_composition(resp, candidates)
            except Exception as exc:
                logger.warning("LLM自动编排失败: %s", exc)

        # 规则式降级：选择最相关的前N个原子
        selected = candidates[:max_atoms]
        return self.compose_sequential(
            [a.id for a in selected],
            name=f"auto_{task_description[:30]}",
        )

    def _select_candidates(self, task_description: str) -> List[SkillAtom]:
        """根据任务描述选择候选原子技能。"""
        # 领域关键词映射
        domain_keywords = {
            "perception": ["观察", "感知", "识别", "observe", "detect", "recognize"],
            "reasoning": ["推理", "分析", "比较", "reason", "analyze", "compare"],
            "validation": ["验证", "检查", "确认", "verify", "check", "validate"],
            "execution": ["执行", "修复", "运行", "execute", "repair", "run"],
            "meta": ["组合", "分解", "编排", "compose", "decompose", "meta"],
        }

        relevant_domains: Set[str] = set()
        for domain, keywords in domain_keywords.items():
            if any(kw in task_description.lower() for kw in keywords):
                relevant_domains.add(domain)

        if not relevant_domains:
            relevant_domains = {"reasoning", "meta"}

        candidates = []
        for domain in relevant_domains:
            candidates.extend(self.library.find_by_domain(domain))

        # 按成功率降序排序
        candidates.sort(key=lambda a: a.success_rate, reverse=True)
        return candidates

    def _parse_composition(
        self, llm_response: str, candidates: List[SkillAtom],
    ) -> ComposedSkill:
        """解析LLM编排响应。"""
        atom_map = {a.id: a for a in candidates}
        # 提取atom_id
        atom_ids = []
        for part in re.split(r"[→|,;\s]+", llm_response):
            part = part.strip()
            if part in atom_map:
                atom_ids.append(part)

        if not atom_ids:
            # 降级：选择前3个
            atom_ids = [a.id for a in candidates[:3]]

        # 检测编排模式
        if "parallel" in llm_response.lower() or "|" in llm_response:
            return self.compose_parallel(atom_ids)
        elif "conditional" in llm_response.lower() or "if" in llm_response.lower():
            return self.compose_conditional(
                atom_ids[0], atom_ids[1] if len(atom_ids) > 1 else atom_ids[0],
                atom_ids[2] if len(atom_ids) > 2 else atom_ids[0],
            )
        else:
            return self.compose_sequential(atom_ids)

    def detect_emergence(
        self, composed: ComposedSkill, actual_performance: float,
    ) -> float:
        """检测涌现——组合效果是否超出各部分之和。

        emergence_score = actual - expected
        expected = 加权平均(各原子成功率)
        emergence_score > 0 说明有正向涌现。
        """
        atoms = [self.library.get_atom(aid) for aid in composed.atom_ids]
        atoms = [a for a in atoms if a is not None]

        if not atoms:
            return 0.0

        # 期望性能 = 各原子成功率的加权平均
        expected = sum(a.success_rate * a.complexity for a in atoms) / max(
            sum(a.complexity for a in atoms), 0.01
        )

        emergence = actual_performance - expected
        composed.emergence_score = round(emergence, 3)
        return emergence

    def build_dependency_graph(self) -> Tuple[Dict[str, List[str]], Dict[str, int]]:
        """构建邻接表表示的技能依赖图及入度表。"""
        adjacency: Dict[str, List[str]] = {}
        in_degree: Dict[str, int] = {}

        atoms = self.library.top_atoms()
        for atom in atoms:
            atom_dict = atom.to_dict()
            name = atom_dict.get("name", "")
            deps = atom_dict.get("dependencies", [])
            if name not in adjacency:
                adjacency[name] = []
            if name not in in_degree:
                in_degree[name] = 0
            for dep in deps:
                if dep not in adjacency:
                    adjacency[dep] = []
                if dep not in in_degree:
                    in_degree[dep] = 0
                adjacency[dep].append(name)
                in_degree[name] = in_degree.get(name, 0) + 1

        # 确保所有依赖项也出现在图中
        for atom in atoms:
            atom_dict = atom.to_dict()
            for dep in atom_dict.get("dependencies", []):
                if dep not in adjacency:
                    adjacency[dep] = []
                if dep not in in_degree:
                    in_degree[dep] = 0

        return adjacency, in_degree

    def kahn_topological_sort(self) -> List[str]:
        """基于入度表的迭代拓扑排序；若存在环则返回空列表。"""
        adjacency, in_degree = self.build_dependency_graph()
        queue = deque([node for node, deg in in_degree.items() if deg == 0])
        topo_order: List[str] = []

        while queue:
            node = queue.popleft()
            topo_order.append(node)
            for neighbor in adjacency.get(node, []):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(topo_order) != len(in_degree):
            return []
        return topo_order

    def dfs_cycle_detection(self) -> Optional[List[str]]:
        """使用三色标记法检测环并返回最小循环路径；无环则返回 None。"""
        adjacency, _ = self.build_dependency_graph()
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {node: WHITE for node in adjacency}
        stack: List[str] = []
        cycles: List[List[str]] = []

        def dfs(node: str) -> None:
            color[node] = GRAY
            stack.append(node)
            for neighbor in adjacency.get(node, []):
                if neighbor not in color:
                    color[neighbor] = WHITE
                if color.get(neighbor) == GRAY:
                    idx = stack.index(neighbor)
                    cycle = stack[idx:] + [neighbor]
                    cycles.append(cycle)
                elif color.get(neighbor, WHITE) == WHITE:
                    dfs(neighbor)
            stack.pop()
            color[node] = BLACK

        for node in list(adjacency.keys()):
            if color[node] == WHITE:
                dfs(node)

        if not cycles:
            return None
        min_cycle = min(cycles, key=len)
        return min_cycle

    def generate_execution_plan(self) -> List[str]:
        """按拓扑序生成执行计划，确保多技能协同进化按正确顺序执行。"""
        topo_order = self.kahn_topological_sort()
        if topo_order:
            return topo_order

        cycle = self.dfs_cycle_detection()
        if cycle:
            adjacency, in_degree = self.build_dependency_graph()
            for i in range(len(cycle) - 1):
                src, dst = cycle[i], cycle[i + 1]
                if dst in adjacency.get(src, []):
                    adjacency[src].remove(dst)
                    in_degree[dst] = max(0, in_degree.get(dst, 0) - 1)
            queue = deque([node for node, deg in in_degree.items() if deg == 0])
            plan: List[str] = []
            while queue:
                node = queue.popleft()
                plan.append(node)
                for neighbor in adjacency.get(node, []):
                    in_degree[neighbor] -= 1
                    if in_degree[neighbor] == 0:
                        queue.append(neighbor)
            return plan

        return []


# ─── SkillEvolution ──────────────────────────────────────────


class SkillEvolution:
    """技能进化——发现新原子+淘汰低效原子+组合爆炸。

    核心机制：
    1. 发现新原子：从成功的组合中提取共性→抽象为新原子
    2. 淘汰低效原子：成功率持续低于阈值的原子被标记为deprecated
    3. 组合爆炸：2^N种潜在组合，优先测试高涌现潜力的组合
    """

    def __init__(
        self,
        library: SkillLibrary,
        composer: SkillComposer,
        llm_client: Any = None,
        deprecation_threshold: float = 0.2,
    ):
        self.library = library
        self.composer = composer
        self.llm_client = llm_client
        self._deprecation_threshold = deprecation_threshold
        self._evolution_counter = 0
        self._deprecated_atoms: List[str] = []

    async def discover_new_atom(
        self, successful_compositions: List[ComposedSkill],
    ) -> Optional[SkillAtom]:
        """从成功的组合中提取共性→抽象为新原子技能。"""
        if len(successful_compositions) < 2:
            return None

        # 找出频繁共现的原子对
        co_occurrence: Dict[Tuple[str, str], int] = defaultdict(int)
        for comp in successful_compositions:
            for i, aid1 in enumerate(comp.atom_ids):
                for aid2 in comp.atom_ids[i+1:]:
                    pair = tuple(sorted([aid1, aid2]))
                    co_occurrence[pair] += 1

        if not co_occurrence:
            return None

        # 最频繁的共现对
        best_pair = max(co_occurrence, key=co_occurrence.get)  # type: ignore
        atom1 = self.library.get_atom(best_pair[0])
        atom2 = self.library.get_atom(best_pair[1])

        if atom1 is None or atom2 is None:
            return None

        self._evolution_counter += 1

        if self.llm_client is not None:
            try:
                prompt = (
                    f"以下两个原子技能经常一起成功使用：\n"
                    f"1. {atom1.name}({atom1.domain}): {atom1.input_schema}→{atom1.output_schema}\n"
                    f"2. {atom2.name}({atom2.domain}): {atom2.input_schema}→{atom2.output_schema}\n"
                    f"请抽象出一个新的原子技能，涵盖两者的共性。\n"
                    f"输出格式：名称 | 领域 | 输入模式 | 输出模式\n"
                )
                resp = await self.llm_client.chat(prompt)
                parts = resp.split("|")
                name = parts[0].strip() if len(parts) >= 1 else f"emerged_{self._evolution_counter}"
                domain = parts[1].strip() if len(parts) >= 2 else "emerged"
                input_s = parts[2].strip() if len(parts) >= 3 else "composite_input"
                output_s = parts[3].strip() if len(parts) >= 4 else "composite_output"
            except Exception as exc:
                logger.warning("LLM新原子发现失败: %s", exc)
                name = f"emerged_{atom1.name}_{atom2.name}"
                domain = "emerged"
                input_s = f"{atom1.input_schema}+{atom2.input_schema}"
                output_s = f"{atom1.output_schema}+{atom2.output_schema}"
        else:
            name = f"emerged_{atom1.name}_{atom2.name}"
            domain = "emerged"
            input_s = f"{atom1.input_schema}+{atom2.input_schema}"
            output_s = f"{atom1.output_schema}+{atom2.output_schema}"

        new_atom = SkillAtom(
            id=f"atom-emerged-{self._evolution_counter:04d}",
            name=name,
            domain=domain,
            input_schema=input_s,
            output_schema=output_s,
            dependencies=[atom1.id, atom2.id],
            complexity=min(atom1.complexity + atom2.complexity, 1.0) * 0.8,
        )
        self.library.register_atom(new_atom)
        logger.info("发现新原子技能: %s (从 %s + %s 涌现)", name, atom1.name, atom2.name)
        return new_atom

    def deprecate_low_performers(self) -> List[str]:
        """淘汰低效原子技能。"""
        deprecated = []
        for atom_id, atom in list(self.library._atoms.items()):
            if (atom.usage_count >= 5 and
                atom.success_rate < self._deprecation_threshold):
                deprecated.append(atom_id)
                self._deprecated_atoms.append(atom_id)
                logger.info("淘汰低效原子技能: %s (成功率=%.2f)", atom.name, atom.success_rate)

        return deprecated

    def get_evolution_report(self) -> SkillEvolutionReport:
        """生成进化报告。"""
        n = self.library.atom_count
        possible = self.library.possible_combinations
        tested = len(self.composer._composition_history)

        return SkillEvolutionReport(
            new_atoms_discovered=self._evolution_counter,
            atoms_deprecated=len(self._deprecated_atoms),
            compositions_tested=tested,
            emergence_detected=sum(
                1 for c in self.composer._composition_history
                if c.emergence_score > 0.1
            ),
            total_combinations_possible=possible,
            total_combinations_tested=tested,
            combination_coverage=round(tested / max(possible, 1), 4),
        )