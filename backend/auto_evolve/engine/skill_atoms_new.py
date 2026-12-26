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
from collections import defaultdict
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

    def detect_cycle_dfs(self, graph: Dict[str, List[str]]) -> Tuple[bool, List[str]]:
        """基于 DFS 检测依赖图中的循环依赖，并返回最小循环路径。

        同时使用 Kahn 拓扑排序进行辅助验证。

        Args:
            graph: 依赖图，键为技能节点名，值为该节点直接依赖的节点名列表。

        Returns:
            二元组 (has_cycle, cycle_path)：
                - has_cycle: 是否存在循环依赖
                - cycle_path: 最小循环路径（首尾节点相同表示闭环）；若无循环则为空列表。
        """
        from collections import deque

        # ---- 1. 构建完整节点集与反向图 ----
        all_nodes: Set[str] = set(graph.keys())
        reverse_graph: Dict[str, Set[str]] = {node: set() for node in graph}

        for node, deps in graph.items():
            for dep in deps:
                all_nodes.add(dep)
                if dep not in reverse_graph:
                    reverse_graph[dep] = set()
                reverse_graph[dep].add(node)

        # ---- 2. Kahn 拓扑排序 ----
        in_degree: Dict[str, int] = {node: len(graph.get(node, [])) for node in all_nodes}

        queue: deque = deque([node for node in all_nodes if in_degree[node] == 0])
        topo_order: List[str] = []

        while queue:
            node = queue.popleft()
            topo_order.append(node)
            for dependent in reverse_graph.get(node, set()):
                in_degree[dependent] -= 1
                if in_degree[dependent] == 0:
                    queue.append(dependent)

        has_cycle_kahn = len(topo_order) != len(all_nodes)

        # ---- 3. DFS 循环检测与最小循环路径搜索 ----
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {node: WHITE for node in all_nodes}
        min_cycle: List[str] = []

        def dfs(node: str, path: List[str]) -> None:
            nonlocal min_cycle
            color[node] = GRAY
            path.append(node)

            for neighbor in graph.get(node, []):
                if neighbor not in color:
                    color[neighbor] = WHITE

                if color[neighbor] == GRAY:
                    # 找到循环：从 path 中提取从 neighbor 到当前节点的闭环路径
                    cycle_start_idx = path.index(neighbor)
                    cycle = path[cycle_start_idx:] + [neighbor]
                    if not min_cycle or len(cycle) < len(min_cycle):
                        min_cycle = cycle[:]
                elif color[neighbor] == WHITE:
                    dfs(neighbor, path)

            path.pop()
            color[node] = BLACK

        for node in all_nodes:
            if color[node] == WHITE:
                dfs(node, [])

        has_cycle = has_cycle_kahn or len(min_cycle) > 0

        return has_cycle, min_cycle

    def kahn_topological_sort(self) -> List[str]:
        """构建依赖图并执行 Kahn 拓扑排序。

        Returns:
            按拓扑序排列的 skill ID 列表。

        Raises:
            ValueError: 检测到循环依赖时，抛出并附带最小循环路径。
        """
        from collections import deque

        graph: Dict[str, List[str]] = {}
        in_degree: Dict[str, int] = {}

        all_skills = self.library.get_all_skills()
        for skill in all_skills:
            sid = skill.id
            if sid not in graph:
                graph[sid] = []
                in_degree[sid] = 0
            for dep in getattr(skill, "dependencies", []):
                if dep not in graph:
                    graph[dep] = []
                    in_degree[dep] = 0
                if sid not in graph[dep]:
                    graph[dep].append(sid)
                in_degree[sid] = in_degree.get(sid, 0) + 1

        queue = deque(sorted([n for n in in_degree if in_degree[n] == 0]))
        topo_order: List[str] = []

        while queue:
            node = queue.popleft()
            topo_order.append(node)
            for neighbor in sorted(graph.get(node, [])):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        if len(topo_order) != len(in_degree):
            cycle_path = self._dfs_find_min_cycle(graph)
            raise ValueError(
                "Cycle detected in skill dependencies: "
                + " -> ".join(cycle_path)
            )

        return topo_order

    def _dfs_find_min_cycle(self, graph: Dict[str, List[str]]) -> List[str]:
        """DFS 循环依赖检测并返回最小循环路径。

        Args:
            graph: 依赖图（邻接表）。

        Returns:
            最小循环路径的节点列表，首尾相同表示闭环；无环时返回空列表。
        """
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {n: WHITE for n in graph}
        parent: Dict[str, Optional[str]] = {n: None for n in graph}
        min_cycle: List[str] = []

        def dfs(node: str) -> None:
            nonlocal min_cycle
            color[node] = GRAY
            for neighbor in graph.get(node, []):
                if neighbor not in color:
                    continue
                if color[neighbor] == GRAY:
                    cycle = self._reconstruct_cycle(parent, node, neighbor)
                    if not min_cycle or len(cycle) < len(min_cycle):
                        min_cycle = cycle
                elif color[neighbor] == WHITE:
                    parent[neighbor] = node
                    dfs(neighbor)
            color[node] = BLACK

        for node in sorted(graph.keys()):
            if color[node] == WHITE:
                dfs(node)

        return min_cycle

    def _reconstruct_cycle(
        self,
        parent: Dict[str, Optional[str]],
        start: str,
        end: str,
    ) -> List[str]:
        """从父指针重建从 start 到 end 再回到 end 的循环路径。

        Args:
            parent: DFS 父指针字典。
            start: 环上最后一个被访问的节点。
            end: 环的入口节点（gray 节点）。

        Returns:
            循环路径列表，首尾相同表示闭环。
        """
        path: List[str] = [end]
        cur: Optional[str] = start
        while cur is not None and cur != end:
            path.append(cur)
            cur = parent.get(cur)
        path.append(end)
        path.reverse()
        return path

    def build_graph(self, skills: List[ComposedSkill] = None) -> Dict[str, List[str]]:
        """构建技能依赖图，并执行 Kahn 拓扑排序与循环依赖检测。

        Args:
            skills: 待构建的技能列表，默认为已组成的技能历史。

        Returns:
            依赖图（邻接表），键为技能名，值为其所依赖的技能名列表。

        Raises:
            ValueError: 检测到循环依赖时抛出，附最小循环路径。
        """
        if skills is None:
            skills = self._composition_history

        graph: Dict[str, List[str]] = {}
        for skill in skills:
            name = skill.name
            if name not in graph:
                graph[name] = []
            deps = getattr(skill, "dependencies", []) or []
            for dep in deps:
                if dep not in graph:
                    graph[dep] = []
                graph[name].append(dep)

        cycle_path = self._detect_cycle_dfs(graph)
        if cycle_path:
            raise ValueError(
                f"检测到循环依赖，最小循环路径: {' -> '.join(cycle_path)}"
            )

        self._last_topological_order = self._kahn_topological_sort(graph)

        return graph

    def _kahn_topological_sort(self, graph: Dict[str, List[str]]) -> List[str]:
        """Kahn 拓扑排序，返回按依赖顺序排列的技能名列表。"""
        in_degree: Dict[str, int] = {node: 0 for node in graph}
        for node in graph:
            for dep in graph[node]:
                if dep in in_degree:
                    in_degree[node] += 1

        from collections import deque

        queue = deque(
            [node for node in in_degree if in_degree[node] == 0]
        )
        result: List[str] = []

        while queue:
            node = queue.popleft()
            result.append(node)
            for other in graph:
                if node in graph[other]:
                    in_degree[other] -= 1
                    if in_degree[other] == 0:
                        queue.append(other)

        return result

    def _detect_cycle_dfs(self, graph: Dict[str, List[str]]) -> Optional[List[str]]:
        """DFS 循环依赖检测，返回最小循环路径；无环返回 None。"""
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {node: WHITE for node in graph}
        path: List[str] = []
        min_cycle: Optional[List[str]] = None

        def dfs(node: str) -> None:
            nonlocal min_cycle
            color[node] = GRAY
            path.append(node)

            for dep in graph.get(node, []):
                if dep not in color:
                    continue
                if color[dep] == GRAY:
                    idx = path.index(dep)
                    cycle = path[idx:] + [dep]
                    if min_cycle is None or len(cycle) < len(min_cycle):
                        min_cycle = list(cycle)
                elif color[dep] == WHITE:
                    dfs(dep)

            path.pop()
            color[node] = BLACK

        for node in graph:
            if color[node] == WHITE:
                dfs(node)

        return min_cycle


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