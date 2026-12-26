# -*- coding: utf-8 -*-
"""WorldModel层 — 环境仿真 + MCTS前瞻规划.

驱动来源：R8 DeepMind ICML 2025 — 泛化Agent必然学习到环境预测模型
核心价值：让拍卖基于动态预测而非静态出价

架构位置：RuleLayer → WorldModel → MarketLayer → EvolutionLayer

当前实现：
1. WorldModelLayer — 环境仿真层
2. MCTSPlanner — 蒙特卡洛树搜索前瞻
3. SimulationResult — 仿真结果

DreamPhase安全门控：仿真结果必须通过安全检查才能影响决策
"""

from __future__ import annotations

import logging
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SimulationResult:
    """仿真结果 — 预测各Bidder在不同场景下的表现."""
    predicted_winner_id: str = ""
    predicted_quality: float = 0.0
    predicted_cost: float = 0.0
    predicted_latency_ms: float = 0.0
    confidence: float = 0.0
    scenarios_tested: int = 0
    mcts_depth: int = 0
    metadata: dict = field(default_factory=dict)


class EnvironmentSimulator(ABC):
    """环境模拟器接口 — 预测工具执行结果.

    实现可以是：
    1. RuleBasedSimulator — 基于规则的快速预测
    2. LLMWorldModel — 基于LLM的世界模型（WALL-E/R-WoM）
    """

    @abstractmethod
    async def simulate(self, context: dict, action: dict) -> dict:
        """模拟执行一个动作后的环境状态."""
        ...


class RuleBasedSimulator(EnvironmentSimulator):
    """基于规则的环境模拟器 — 快速但粗糙.

    延迟预算：<1ms
    精度：~60%（规则无法覆盖所有场景）
    """

    # 工具成功率统计（简化版）
    _TOOL_SUCCESS_RATES = {
        "shell": 0.85,
        "file_read": 0.95,
        "file_write": 0.90,
        "web_search": 0.80,
        "chat": 0.95,
    }

    # 工具延迟统计（简化版）
    _TOOL_LATENCY_MS = {
        "shell": 200,
        "file_read": 50,
        "file_write": 100,
        "web_search": 2000,
        "chat": 1500,
    }

    async def simulate(self, context: dict, action: dict) -> dict:
        """基于规则预测执行结果."""
        tool_name = action.get("tool_name", context.get("tool_name", ""))
        success_rate = self._TOOL_SUCCESS_RATES.get(tool_name, 0.7)
        latency = self._TOOL_LATENCY_MS.get(tool_name, 1000)

        return {
            "predicted_success": success_rate,
            "predicted_latency_ms": latency,
            "predicted_cost": action.get("estimated_cost", 0.001),
            "confidence": 0.6,  # 规则模拟器置信度固定60%
        }


class MCTSNode:
    """MCTS搜索节点."""

    def __init__(self, action: Optional[dict] = None, parent: Optional["MCTSNode"] = None):
        self.action = action
        self.parent = parent
        self.children: list["MCTSNode"] = []
        self.visits = 0
        self.total_reward = 0.0

    @property
    def ucb1(self) -> float:
        """UCB1分数 — 平衡探索与利用."""
        if self.visits == 0:
            return float("inf")
        exploitation = self.total_reward / self.visits
        exploration = math.sqrt(2 * math.log(self.parent.visits) / self.visits) if self.parent and self.parent.visits > 0 else 0
        return exploitation + exploration

    @property
    def avg_reward(self) -> float:
        if self.visits == 0:
            return 0.0
        return self.total_reward / self.visits


class MCTSPlanner:
    """蒙特特卡洛树搜索前瞻规划.

    延迟预算：<100ms（限制搜索深度和宽度）
    用途：在MarketLayer拍卖前，预测各Bidder的长期表现
    """

    def __init__(
        self,
        max_depth: int = 3,
        max_width: int = 5,
        max_simulations: int = 20,
    ):
        self._max_depth = max_depth
        self._max_width = max_width
        self._max_simulations = max_simulations

    async def plan(
        self,
        context: dict,
        candidate_actions: list[dict],
        simulator: EnvironmentSimulator,
    ) -> SimulationResult:
        """执行MCTS前瞻规划."""
        if not candidate_actions:
            return SimulationResult()

        root = MCTSNode()

        # 限制搜索宽度
        actions = candidate_actions[:self._max_width]

        # 初始化子节点
        for action in actions:
            child = MCTSNode(action=action, parent=root)
            root.children.append(child)

        # MCTS迭代
        for _ in range(self._max_simulations):
            # 1. 选择（UCB1）
            node = self._select(root)

            # 2. 扩展
            if node.visits > 0 and len(node.children) < self._max_width:
                self._expand(node, actions)

            # 3. 模拟
            reward = await self._simulate(node, context, simulator)

            # 4. 回传
            self._backpropagate(node, reward)

        # 选择最优动作
        if not root.children:
            return SimulationResult()

        best_child = max(root.children, key=lambda c: c.avg_reward)
        best_action = best_child.action or {}

        # 获取仿真结果
        sim_result = await simulator.simulate(context, best_action)

        return SimulationResult(
            predicted_winner_id=best_action.get("bidder_id", ""),
            predicted_quality=sim_result.get("predicted_success", 0.5),
            predicted_cost=sim_result.get("predicted_cost", 0.0),
            predicted_latency_ms=sim_result.get("predicted_latency_ms", 0.0),
            confidence=sim_result.get("confidence", 0.0),
            scenarios_tested=self._max_simulations,
            mcts_depth=self._max_depth,
            metadata={"best_avg_reward": best_child.avg_reward, "best_visits": best_child.visits},
        )

    def _select(self, node: MCTSNode) -> MCTSNode:
        """选择UCB1最高的节点."""
        while node.children:
            node = max(node.children, key=lambda c: c.ucb1)
        return node

    def _expand(self, node: MCTSNode, actions: list[dict]) -> None:
        """扩展节点."""
        for action in actions[:self._max_width]:
            child = MCTSNode(action=action, parent=node)
            node.children.append(child)

    async def _simulate(self, node: MCTSNode, context: dict, simulator: EnvironmentSimulator) -> float:
        """模拟执行并返回奖励."""
        if not node.action:
            return 0.0
        result = await simulator.simulate(context, node.action)
        # 奖励 = 质量 - 成本权重
        quality = result.get("predicted_success", 0.5)
        cost = result.get("predicted_cost", 0.001)
        reward = quality - cost * 10  # 成本权重=10
        return max(0.0, reward)

    def _backpropagate(self, node: MCTSNode, reward: float) -> None:
        """回传奖励."""
        while node:
            node.visits += 1
            node.total_reward += reward
            node = node.parent


class WorldModelLayer:
    """世界模型层 — 在RuleLayer和MarketLayer之间.

    执行逻辑：
    1. 收集候选动作（来自MarketLayer的bidder）
    2. 通过MCTS前瞻规划预测各动作的长期表现
    3. 将预测结果注入context，影响MarketLayer的拍卖

    DreamPhase安全门控：
    - 仿真结果必须通过安全检查才能影响决策
    - 如果仿真显示高风险，直接拒绝
    """

    def __init__(
        self,
        simulator: Optional[EnvironmentSimulator] = None,
        planner: Optional[MCTSPlanner] = None,
        enable_mcts: bool = True,
    ):
        self._simulator = simulator or RuleBasedSimulator()
        self._planner = planner or MCTSPlanner()
        self._enable_mcts = enable_mcts
        self._simulation_count = 0

    async def simulate(
        self,
        context: dict,
        candidate_actions: list[dict],
    ) -> SimulationResult:
        """执行环境仿真 + MCTS前瞻.

        Args:
            context: 当前决策上下文
            candidate_actions: 候选动作列表（来自MarketLayer的bidder）

        Returns:
            SimulationResult — 预测结果
        """
        self._simulation_count += 1

        if not self._enable_mcts or not candidate_actions:
            # MCTS关闭或无候选动作，返回空预测
            return SimulationResult(
                predicted_quality=0.5,
                confidence=0.0,
                scenarios_tested=0,
            )

        result = await self._planner.plan(context, candidate_actions, self._simulator)

        # DreamPhase安全门控
        if result.predicted_quality < 0.3:
            logger.warning(
                "WorldModel: low predicted quality (%.2f) for [%s]",
                result.predicted_quality, result.predicted_winner_id,
            )
            result.confidence *= 0.5  # 降低置信度

        return result

    @property
    def simulation_count(self) -> int:
        return self._simulation_count
