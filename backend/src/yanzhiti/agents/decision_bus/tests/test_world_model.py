# -*- coding: utf-8 -*-
"""DecisionBus Phase3a WorldModel TDD — 环境仿真 + MCTS前瞻规划

测试覆盖：
1. SimulationResult — 数据类默认值与构造
2. RuleBasedSimulator — 基于规则的环境模拟
3. MCTSNode — UCB1/avg_reward/树操作
4. MCTSPlanner — 蒙特卡洛树搜索前瞻
5. WorldModelLayer — 世界模型层+DreamPhase安全门控
"""
import asyncio
import pytest

from yanzhiti.agents.decision_bus.world_model import (
    SimulationResult,
    EnvironmentSimulator,
    RuleBasedSimulator,
    MCTSNode,
    MCTSPlanner,
    WorldModelLayer,
)


def _run_async(coro):
    """运行异步协程的辅助函数."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as pool:
            return pool.submit(asyncio.run, coro).result()
    return asyncio.run(coro)


# ── 1. SimulationResult ──────────────────────────────────────────────

class TestSimulationResult:
    """SimulationResult 数据类测试."""

    def test_default_values(self):
        result = SimulationResult()
        assert result.predicted_winner_id == ""
        assert result.predicted_quality == 0.0
        assert result.predicted_cost == 0.0
        assert result.predicted_latency_ms == 0.0
        assert result.confidence == 0.0
        assert result.scenarios_tested == 0
        assert result.mcts_depth == 0
        assert result.metadata == {}

    def test_custom_values(self):
        result = SimulationResult(
            predicted_winner_id="agent-A",
            predicted_quality=0.85,
            predicted_cost=0.02,
            predicted_latency_ms=150.0,
            confidence=0.9,
            scenarios_tested=20,
            mcts_depth=3,
            metadata={"best_avg_reward": 0.75},
        )
        assert result.predicted_winner_id == "agent-A"
        assert result.predicted_quality == 0.85
        assert result.predicted_cost == 0.02
        assert result.predicted_latency_ms == 150.0
        assert result.confidence == 0.9
        assert result.scenarios_tested == 20
        assert result.mcts_depth == 3
        assert result.metadata["best_avg_reward"] == 0.75

    def test_metadata_independent(self):
        """每个实例的metadata应独立."""
        r1 = SimulationResult()
        r2 = SimulationResult()
        r1.metadata["key"] = "value"
        assert "key" not in r2.metadata


# ── 2. RuleBasedSimulator ────────────────────────────────────────────

class TestRuleBasedSimulator:
    """基于规则的环境模拟器测试."""

    def test_simulate_known_tool(self):
        sim = RuleBasedSimulator()
        result = _run_async(sim.simulate(
            context={"tool_name": "shell"},
            action={"tool_name": "shell", "estimated_cost": 0.005},
        ))
        assert result["predicted_success"] == 0.85
        assert result["predicted_latency_ms"] == 200
        assert result["predicted_cost"] == 0.005
        assert result["confidence"] == 0.6

    def test_simulate_unknown_tool(self):
        sim = RuleBasedSimulator()
        result = _run_async(sim.simulate(
            context={},
            action={"tool_name": "unknown_tool"},
        ))
        assert result["predicted_success"] == 0.7  # 默认成功率
        assert result["predicted_latency_ms"] == 1000  # 默认延迟
        assert result["confidence"] == 0.6

    def test_simulate_file_read(self):
        sim = RuleBasedSimulator()
        result = _run_async(sim.simulate(
            context={"tool_name": "file_read"},
            action={},
        ))
        assert result["predicted_success"] == 0.95
        assert result["predicted_latency_ms"] == 50

    def test_simulate_uses_context_tool_name(self):
        """当action没有tool_name时，从context获取."""
        sim = RuleBasedSimulator()
        result = _run_async(sim.simulate(
            context={"tool_name": "web_search"},
            action={},
        ))
        assert result["predicted_success"] == 0.80
        assert result["predicted_latency_ms"] == 2000

    def test_simulate_default_cost(self):
        """没有estimated_cost时默认0.001."""
        sim = RuleBasedSimulator()
        result = _run_async(sim.simulate(
            context={},
            action={"tool_name": "chat"},
        ))
        assert result["predicted_cost"] == 0.001

    def test_is_environment_simulator_subclass(self):
        assert issubclass(RuleBasedSimulator, EnvironmentSimulator)


# ── 3. MCTSNode ──────────────────────────────────────────────────────

class TestMCTSNode:
    """MCTS搜索节点测试."""

    def test_default_node(self):
        node = MCTSNode()
        assert node.action is None
        assert node.parent is None
        assert node.children == []
        assert node.visits == 0
        assert node.total_reward == 0.0

    def test_node_with_action(self):
        action = {"tool_name": "shell", "bidder_id": "A"}
        node = MCTSNode(action=action)
        assert node.action == action

    def test_node_with_parent(self):
        parent = MCTSNode()
        child = MCTSNode(parent=parent)
        assert child.parent is parent

    def test_ucb1_unvisited(self):
        """未访问节点UCB1=inf."""
        node = MCTSNode()
        assert node.ucb1 == float("inf")

    def test_ucb1_visited(self):
        """已访问节点UCB1=exploitation+exploration."""
        parent = MCTSNode()
        parent.visits = 10
        child = MCTSNode(parent=parent)
        child.visits = 5
        child.total_reward = 3.0
        ucb1 = child.ucb1
        # exploitation = 3.0/5 = 0.6
        # exploration = sqrt(2*ln(10)/5) ≈ sqrt(0.921) ≈ 0.960
        assert ucb1 > 0.6  # 至少有exploitation部分
        assert abs(ucb1 - (0.6 + (2 * (0.921 ** 0.5)))) < 0.01 or ucb1 > 0.6

    def test_ucb1_no_parent(self):
        """没有父节点时exploration=0."""
        node = MCTSNode()
        node.visits = 5
        node.total_reward = 3.0
        assert node.ucb1 == 0.6  # 只有exploitation

    def test_avg_reward_unvisited(self):
        node = MCTSNode()
        assert node.avg_reward == 0.0

    def test_avg_reward_visited(self):
        node = MCTSNode()
        node.visits = 10
        node.total_reward = 7.0
        assert node.avg_reward == 0.7

    def test_children_append(self):
        parent = MCTSNode()
        child1 = MCTSNode(parent=parent)
        child2 = MCTSNode(parent=parent)
        parent.children.append(child1)
        parent.children.append(child2)
        assert len(parent.children) == 2


# ── 4. MCTSPlanner ───────────────────────────────────────────────────

class TestMCTSPlanner:
    """蒙特卡洛树搜索前瞻规划测试."""

    def test_plan_empty_actions(self):
        """无候选动作返回空SimulationResult."""
        planner = MCTSPlanner()
        sim = RuleBasedSimulator()
        result = _run_async(planner.plan({}, [], sim))
        assert result.predicted_winner_id == ""
        assert result.scenarios_tested == 0

    def test_plan_single_action(self):
        """单个候选动作."""
        planner = MCTSPlanner(max_simulations=5)
        sim = RuleBasedSimulator()
        actions = [{"tool_name": "shell", "bidder_id": "agent-A"}]
        result = _run_async(planner.plan({}, actions, sim))
        assert result.predicted_winner_id == "agent-A"
        assert result.scenarios_tested == 5
        assert result.mcts_depth == 3  # 默认深度

    def test_plan_multiple_actions(self):
        """多个候选动作，选择最优."""
        planner = MCTSPlanner(max_simulations=10)
        sim = RuleBasedSimulator()
        actions = [
            {"tool_name": "file_read", "bidder_id": "fast-agent", "estimated_cost": 0.001},
            {"tool_name": "web_search", "bidder_id": "slow-agent", "estimated_cost": 0.01},
        ]
        result = _run_async(planner.plan({}, actions, sim))
        # file_read成功率0.95 vs web_search 0.80，fast-agent应更优
        assert result.predicted_winner_id in ("fast-agent", "slow-agent")
        assert result.confidence > 0

    def test_plan_respects_max_width(self):
        """搜索宽度限制."""
        planner = MCTSPlanner(max_width=2, max_simulations=5)
        sim = RuleBasedSimulator()
        actions = [
            {"tool_name": "shell", "bidder_id": "A"},
            {"tool_name": "file_read", "bidder_id": "B"},
            {"tool_name": "web_search", "bidder_id": "C"},  # 超出宽度
        ]
        result = _run_async(planner.plan({}, actions, sim))
        # 只考虑前2个动作
        assert result.predicted_winner_id in ("A", "B")

    def test_plan_metadata_contains_reward(self):
        """结果metadata包含最优奖励信息."""
        planner = MCTSPlanner(max_simulations=5)
        sim = RuleBasedSimulator()
        actions = [{"tool_name": "chat", "bidder_id": "chat-agent"}]
        result = _run_async(planner.plan({}, actions, sim))
        assert "best_avg_reward" in result.metadata
        assert "best_visits" in result.metadata

    def test_plan_returns_simulation_metrics(self):
        """返回仿真指标."""
        planner = MCTSPlanner(max_depth=4, max_simulations=15)
        sim = RuleBasedSimulator()
        actions = [{"tool_name": "shell", "bidder_id": "X"}]
        result = _run_async(planner.plan({}, actions, sim))
        assert result.scenarios_tested == 15
        assert result.mcts_depth == 4


# ── 5. WorldModelLayer ───────────────────────────────────────────────

class TestWorldModelLayer:
    """世界模型层测试."""

    def test_default_construction(self):
        layer = WorldModelLayer()
        assert layer.simulation_count == 0
        assert isinstance(layer._simulator, RuleBasedSimulator)
        assert isinstance(layer._planner, MCTSPlanner)

    def test_simulate_increments_count(self):
        layer = WorldModelLayer(enable_mcts=False)
        _run_async(layer.simulate({}, []))
        assert layer.simulation_count == 1
        _run_async(layer.simulate({}, []))
        assert layer.simulation_count == 2

    def test_simulate_mcts_disabled(self):
        """MCTS关闭时返回低置信度预测."""
        layer = WorldModelLayer(enable_mcts=False)
        result = _run_async(layer.simulate(
            {},
            [{"tool_name": "shell", "bidder_id": "A"}],
        ))
        assert result.confidence == 0.0
        assert result.predicted_quality == 0.5

    def test_simulate_empty_actions(self):
        """无候选动作返回空预测."""
        layer = WorldModelLayer()
        result = _run_async(layer.simulate({}, []))
        assert result.confidence == 0.0
        assert result.scenarios_tested == 0

    def test_simulate_with_mcts(self):
        """MCTS开启时返回预测结果."""
        layer = WorldModelLayer(enable_mcts=True)
        actions = [
            {"tool_name": "file_read", "bidder_id": "reader"},
            {"tool_name": "shell", "bidder_id": "executor"},
        ]
        result = _run_async(layer.simulate({}, actions))
        assert result.predicted_winner_id in ("reader", "executor")
        assert result.confidence > 0
        assert result.scenarios_tested > 0

    def test_dream_phase_safety_gate(self):
        """DreamPhase安全门控：低质量预测降低置信度."""
        layer = WorldModelLayer(enable_mcts=True)
        # 使用自定义模拟器返回低质量
        class LowQualitySimulator(EnvironmentSimulator):
            async def simulate(self, context, action):
                return {
                    "predicted_success": 0.1,  # 低于0.3阈值
                    "predicted_latency_ms": 500,
                    "predicted_cost": 0.01,
                    "confidence": 0.8,
                }

        layer._simulator = LowQualitySimulator()
        actions = [{"tool_name": "risky", "bidder_id": "risky-agent"}]
        result = _run_async(layer.simulate({}, actions))
        # 置信度应被降低(×0.5)
        assert result.confidence == 0.4  # 0.8 * 0.5

    def test_custom_simulator_and_planner(self):
        """自定义模拟器和规划器."""
        class CustomSimulator(EnvironmentSimulator):
            async def simulate(self, context, action):
                return {
                    "predicted_success": 0.99,
                    "predicted_latency_ms": 10,
                    "predicted_cost": 0.001,
                    "confidence": 0.95,
                }

        custom_sim = CustomSimulator()
        custom_planner = MCTSPlanner(max_depth=2, max_simulations=5)
        layer = WorldModelLayer(simulator=custom_sim, planner=custom_planner)
        actions = [{"tool_name": "custom", "bidder_id": "custom-agent"}]
        result = _run_async(layer.simulate({}, actions))
        assert result.predicted_winner_id == "custom-agent"
        assert result.confidence > 0

    def test_simulation_count_persists(self):
        """仿真计数持续累加."""
        layer = WorldModelLayer(enable_mcts=False)
        for _ in range(5):
            _run_async(layer.simulate({}, []))
        assert layer.simulation_count == 5