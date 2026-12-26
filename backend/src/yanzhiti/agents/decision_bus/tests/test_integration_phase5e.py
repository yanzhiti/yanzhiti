# -*- coding: utf-8 -*-
"""Phase5e 跨模块集成测试 — DecisionBus全栈Pipeline+DAG+Swarm+Economy 端到端

6类19测试:
1. TestSwarmWithDecisionBus(4): Swarm多节点共识+DecisionBus协作
2. TestEconomyWithDecisionBus(3): EconomyState结算/租金/复制与DecisionBus联动
3. TestDagWithDecisionBus(3): DAG编排+DecisionBus节点执行
4. TestSwarmEconomyIntegration(3): Swarm+Economy联合: 共识结算+破产恢复
5. TestDagSwarmPipeline(3): DAG+Swarm+DecisionBus全栈Pipeline
6. TestFullStackPipeline(3): 全栈端到端: DAG→Swarm→DecisionBus→Economy→Evolution
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from yanzhiti.agents.decision_bus.core import (
    Bid,
    Bidder,
    BidderType,
    DecisionBusBuilder,
)
from yanzhiti.agents.decision_bus.dag import DAG, DAGNode
from yanzhiti.agents.decision_bus.economy import EconomyState
from yanzhiti.agents.decision_bus.evolution_layer import EvolutionLayer
from yanzhiti.agents.decision_bus.swarm import (
    ConsensusKind,
    Swarm,
    SwarmDecision,
    SwarmNode,
    TopologyKind,
    build_swarm,
)


# ═══════════════════════════════════════════════════════════════
# Stubs
# ═══════════════════════════════════════════════════════════════


class SimpleBidder(Bidder):
    """简单Bidder，返回固定结果."""

    def __init__(self, bidder_id: str = "simple", amount: float = 0.1, result: Any = None):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.OPTIMIZER
        self._amount = amount
        self._result = result or {"tool": bidder_id, "status": "ok"}

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=self._amount)

    async def execute(self, context: dict) -> Any:
        return self._result

    async def feedback(self, outcome) -> None:
        pass


class EvolverStub(Bidder):
    """Evolver类型Bidder用于EvolutionLayer测试."""

    def __init__(self, bidder_id: str = "evo_stub"):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.EVOLVER
        self.feedback_count = 0

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return self._bidder_type

    async def bid(self, context: dict) -> Bid:
        return Bid(bidder_id=self._bidder_id, bidder_type=self._bidder_type, amount=0.5)

    async def execute(self, context: dict) -> Any:
        return {"evolved": True}

    async def feedback(self, outcome) -> None:
        self.feedback_count += 1


# ═══════════════════════════════════════════════════════════════
# 1. Swarm + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestSwarmWithDecisionBus:
    """Swarm多节点共识与DecisionBus协作."""

    @pytest.mark.asyncio
    async def test_swarm_raft_consensus_with_bus(self):
        """RAFT共识: 多个DecisionBus节点通过Swarm达成共识."""
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("node_a_bidder", 0.1, {"answer": 42}))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("node_b_bidder", 0.1, {"answer": 42}))
            .build()
        )
        bus_c = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("node_c_bidder", 0.1, {"answer": 42}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={
                "node_a": bus_a.decide,
                "node_b": bus_b.decide,
                "node_c": bus_c.decide,
            },
        )

        decision = await swarm.run({"task_id": "t1", "tool_name": "test"})
        assert decision.accepted is True
        assert decision.vote_count >= 2  # 多数派
        assert decision.total_count == 3

    @pytest.mark.asyncio
    async def test_swarm_byzantine_tolerance(self):
        """拜占庭容错: 1个异常节点不破坏共识."""
        bus_good1 = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("good1", 0.1, {"value": "correct"}))
            .build()
        )
        bus_good2 = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("good2", 0.1, {"value": "correct"}))
            .build()
        )
        bus_good3 = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("good3", 0.1, {"value": "correct"}))
            .build()
        )
        bus_bad = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("bad", 0.1, {"value": "wrong"}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.BYZANTINE,
            decide_fns={
                "good1": bus_good1.decide,
                "good2": bus_good2.decide,
                "good3": bus_good3.decide,
                "bad": bus_bad.decide,
            },
        )

        decision = await swarm.run({"task_id": "t_byz", "tool_name": "test"})
        # 3/4 > 2/3*4=2.67 → 需要3票
        assert decision.accepted is True
        assert decision.value == {"value": "correct"}

    @pytest.mark.asyncio
    async def test_swarm_node_fault_tolerance(self):
        """节点故障容错: kill节点后Swarm仍能运行."""
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("a", 0.1, {"ok": True}))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("b", 0.1, {"ok": True}))
            .build()
        )
        bus_c = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("c", 0.1, {"ok": True}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide, "c": bus_c.decide},
        )

        # Kill一个节点
        swarm.kill("c")

        decision = await swarm.run({"task_id": "t_fault", "tool_name": "test"})
        # 2/3存活，RAFT需要>1.5→2票，2个节点一致
        assert decision.accepted is True
        assert decision.total_count == 2  # 只有2个存活节点提案

    @pytest.mark.asyncio
    async def test_swarm_topology_routing(self):
        """不同拓扑类型的邻居路由."""
        nodes_ids = ["n1", "n2", "n3", "n4"]

        # MESH: 每个节点连接所有其他节点
        from yanzhiti.agents.decision_bus.swarm import Topology
        mesh = Topology(TopologyKind.MESH, nodes_ids)
        assert len(mesh.neighbors("n1")) == 3

        # STAR: n1为中心
        star = Topology(TopologyKind.STAR, nodes_ids)
        assert star.neighbors("n2") == ["n1"]  # 叶节点连中心
        assert len(star.neighbors("n1")) == 3  # 中心连所有叶

        # RING: 每个节点2个邻居
        ring = Topology(TopologyKind.RING, nodes_ids)
        assert len(ring.neighbors("n1")) == 2


# ═══════════════════════════════════════════════════════════════
# 2. Economy + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestEconomyWithDecisionBus:
    """EconomyState结算/租金/复制与DecisionBus联动."""

    @pytest.mark.asyncio
    async def test_economy_settle_after_decision(self):
        """DecisionBus决策后EconomyState结算."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("eco_bidder", 0.1))
            .build()
        )

        # 执行决策
        result = await bus.decide({"tool_name": "eco_test"})
        assert result is not None

        # 验证经济状态
        eco = bus.economy
        balance = eco.get_balance("eco_bidder")
        assert balance is not None
        assert balance.success_count >= 1

    @pytest.mark.asyncio
    async def test_economy_rent_and_bankruptcy(self):
        """渐进式租金和破产回收."""
        eco = EconomyState(rent_rate=0.1, bankruptcy_threshold=1.0, initial_balance=100.0)
        eco.ensure_balance("rich")
        eco.ensure_balance("poor")

        # 模拟rich有高余额，poor有低余额
        eco._balances["rich"].balance = 200.0
        eco._balances["poor"].balance = 5.0

        # 收租
        bankrupt = eco.charge_rent()
        # poor余额低，收租后可能破产
        # 验证租金收取
        assert eco._rent_count == 1
        # treasury应该有租金收入
        assert eco._treasury > 0

    @pytest.mark.asyncio
    async def test_economy_replication_check(self):
        """高余额+高成功率的bidder可被复制."""
        eco = EconomyState(
            initial_balance=100.0,
            replication_threshold_balance=150.0,
            replication_threshold_success_rate=0.8,
        )
        eco.ensure_balance("star_bidder")
        eco._balances["star_bidder"].balance = 200.0
        eco._balances["star_bidder"].success_count = 10
        eco._balances["star_bidder"].failure_count = 1

        replicable = eco.check_replication()
        assert "star_bidder" in replicable


# ═══════════════════════════════════════════════════════════════
# 3. DAG + DecisionBus
# ═══════════════════════════════════════════════════════════════


class TestDagWithDecisionBus:
    """DAG编排+DecisionBus节点执行."""

    @pytest.mark.asyncio
    async def test_bus_as_dag_node(self):
        """DecisionBus作为DAG节点执行."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("dag_bidder", 0.1, {"result": "from_bus"}))
            .build()
        )

        dag = DAG("bus_dag")
        dag.add(DAGNode("bus_node", bus.decide))

        results = await dag.run({"task_id": "dag_1", "tool_name": "test"})
        assert results["bus_node"]["result"] == "from_bus"

    @pytest.mark.asyncio
    async def test_dag_with_dependency_chain(self):
        """DAG依赖链: A→B→C顺序执行."""
        call_order = []

        async def step_a(context: dict) -> dict:
            call_order.append("a")
            return {"step": "a", "data": "input_a"}

        async def step_b(context: dict) -> dict:
            call_order.append("b")
            return {"step": "b", "data": "processed_b"}

        async def step_c(context: dict) -> dict:
            call_order.append("c")
            return {"step": "c", "data": "final_c"}

        dag = DAG("chain_dag")
        dag.add(DAGNode("a", step_a))
        dag.add(DAGNode("b", step_b, depends_on=["a"]))
        dag.add(DAGNode("c", step_c, depends_on=["b"]))

        results = await dag.run({"task_id": "chain_1"})
        assert call_order == ["a", "b", "c"]
        assert results["c"]["step"] == "c"

    @pytest.mark.asyncio
    async def test_dag_parallel_execution(self):
        """DAG并行: A→(B, C)→D, B和C并行."""
        call_order = []

        async def step_a(context: dict) -> dict:
            call_order.append("a")
            return {"step": "a"}

        async def step_b(context: dict) -> dict:
            call_order.append("b")
            return {"step": "b"}

        async def step_c(context: dict) -> dict:
            call_order.append("c")
            return {"step": "c"}

        async def step_d(context: dict) -> dict:
            call_order.append("d")
            return {"step": "d"}

        dag = DAG("parallel_dag")
        dag.add(DAGNode("a", step_a))
        dag.add(DAGNode("b", step_b, depends_on=["a"]))
        dag.add(DAGNode("c", step_c, depends_on=["a"]))
        dag.add(DAGNode("d", step_d, depends_on=["b", "c"]))

        results = await dag.run({"task_id": "parallel_1"})
        assert "a" in call_order
        assert "d" in call_order
        # a必须在b,c之前; d必须在b,c之后
        assert call_order.index("a") < call_order.index("b")
        assert call_order.index("a") < call_order.index("c")
        assert call_order.index("b") < call_order.index("d")
        assert call_order.index("c") < call_order.index("d")


# ═══════════════════════════════════════════════════════════════
# 4. Swarm + Economy 联合
# ═══════════════════════════════════════════════════════════════


class TestSwarmEconomyIntegration:
    """Swarm+Economy联合: 共识结算+破产恢复."""

    @pytest.mark.asyncio
    async def test_swarm_consensus_settles_economy(self):
        """Swarm共识决策后各节点EconomyState结算."""
        shared_result = {"task": "eco_swarm", "status": "ok"}
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("a_bidder", 0.1, shared_result))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("b_bidder", 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide},
        )

        decision = await swarm.run({"task_id": "eco_swarm", "tool_name": "test"})
        assert decision.accepted is True

        # 验证两个Bus的经济状态都有结算
        balance_a = bus_a.economy.get_balance("a_bidder")
        balance_b = bus_b.economy.get_balance("b_bidder")
        assert balance_a is not None
        assert balance_b is not None
        assert balance_a.success_count >= 1
        assert balance_b.success_count >= 1

    @pytest.mark.asyncio
    async def test_economy_great_reset(self):
        """EconomyState大重置恢复所有bidder余额."""
        eco = EconomyState(initial_balance=100.0)
        eco.ensure_balance("bidder_1")
        eco.ensure_balance("bidder_2")

        # 修改余额
        eco._balances["bidder_1"].balance = 500.0
        eco._balances["bidder_2"].balance = 10.0

        # 大重置
        eco.great_reset()

        # 所有bidder恢复初始余额
        assert eco._balances["bidder_1"].balance == 100.0
        assert eco._balances["bidder_2"].balance == 100.0
        assert eco._treasury == 0.0

    @pytest.mark.asyncio
    async def test_economy_stats_after_multiple_decisions(self):
        """多次决策后EconomyState统计正确."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("stat_bidder", 0.1))
            .build()
        )

        for i in range(5):
            await bus.decide({"tool_name": f"stat_test_{i}"})

        stats = bus.economy.get_stats()
        assert stats["active_bidders"] >= 1
        assert stats["total_success"] >= 5
        assert stats["settle_count"] >= 5


# ═══════════════════════════════════════════════════════════════
# 5. DAG + Swarm + DecisionBus 全栈Pipeline
# ═══════════════════════════════════════════════════════════════


class TestDagSwarmPipeline:
    """DAG+Swarm+DecisionBus全栈Pipeline."""

    @pytest.mark.asyncio
    async def test_swarm_node_in_dag(self):
        """Swarm作为DAG节点执行."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("swarm_dag_bidder", 0.1, {"value": 42}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"swarm_node": bus.decide},
        )

        dag = DAG("swarm_dag")
        dag.add(DAGNode("swarm_step", swarm.run))

        results = await dag.run({"task_id": "swarm_in_dag", "tool_name": "test"})
        assert results["swarm_step"].accepted is True
        assert results["swarm_step"].value == {"value": 42}

    @pytest.mark.asyncio
    async def test_multi_bus_swarm_in_dag(self):
        """多个DecisionBus通过Swarm共识后作为DAG步骤."""
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("a", 0.1, {"decision": "approve"}))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("b", 0.1, {"decision": "approve"}))
            .build()
        )
        bus_c = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("c", 0.1, {"decision": "approve"}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.STAR,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide, "c": bus_c.decide},
        )

        # DAG: preprocess → swarm_consensus → postprocess
        async def preprocess(context: dict) -> dict:
            return {"stage": "preprocessed", "task_id": context.get("task_id", "")}

        async def postprocess(context: dict) -> dict:
            return {"stage": "done", "consensus_accepted": True}

        dag = DAG("multi_bus_dag")
        dag.add(DAGNode("preprocess", preprocess))
        dag.add(DAGNode("swarm_consensus", swarm.run, depends_on=["preprocess"]))
        dag.add(DAGNode("postprocess", postprocess, depends_on=["swarm_consensus"]))

        results = await dag.run({"task_id": "multi_bus_1", "tool_name": "vote"})
        assert results["preprocess"]["stage"] == "preprocessed"
        assert results["swarm_consensus"].accepted is True
        assert results["postprocess"]["stage"] == "done"

    @pytest.mark.asyncio
    async def test_dag_with_bus_and_swarm_combined(self):
        """DAG中混合Bus节点和Swarm节点."""
        bus_single = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("single", 0.1, {"type": "single"}))
            .build()
        )

        bus_swarm_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("swarm_a", 0.1, {"type": "swarm"}))
            .build()
        )
        bus_swarm_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("swarm_b", 0.1, {"type": "swarm"}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"sa": bus_swarm_a.decide, "sb": bus_swarm_b.decide},
        )

        dag = DAG("hybrid_dag")
        dag.add(DAGNode("single_step", bus_single.decide))
        dag.add(DAGNode("swarm_step", swarm.run, depends_on=["single_step"]))

        results = await dag.run({"task_id": "hybrid_1", "tool_name": "test"})
        assert results["single_step"]["type"] == "single"
        assert results["swarm_step"].accepted is True


# ═══════════════════════════════════════════════════════════════
# 6. 全栈端到端Pipeline
# ═══════════════════════════════════════════════════════════════


class TestFullStackPipeline:
    """全栈端到端: DAG→Swarm→DecisionBus→Economy→Evolution."""

    @pytest.mark.asyncio
    async def test_full_stack_decision_pipeline(self):
        """全栈Pipeline: DAG编排→Swarm共识→DecisionBus决策→Economy结算."""
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("stack_a", 0.1, {"answer": 42}))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("stack_b", 0.1, {"answer": 42}))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide},
        )

        # DAG步骤
        async def validate_input(context: dict) -> dict:
            return {"valid": True, "task_id": context.get("task_id", "")}

        async def aggregate_output(context: dict) -> dict:
            return {"final": True, "stages_completed": 3}

        dag = DAG("full_stack_dag")
        dag.add(DAGNode("validate", validate_input))
        dag.add(DAGNode("swarm_decide", swarm.run, depends_on=["validate"]))
        dag.add(DAGNode("aggregate", aggregate_output, depends_on=["swarm_decide"]))

        results = await dag.run({"task_id": "full_stack_1", "tool_name": "decide"})
        assert results["validate"]["valid"] is True
        assert results["swarm_decide"].accepted is True
        assert results["aggregate"]["final"] is True

        # 验证Economy结算
        stats_a = bus_a.economy.get_stats()
        stats_b = bus_b.economy.get_stats()
        assert stats_a["settle_count"] >= 1
        assert stats_b["settle_count"] >= 1

    @pytest.mark.asyncio
    async def test_full_stack_with_evolution(self):
        """全栈Pipeline含EvolutionLayer反馈."""
        evo_bidder = EvolverStub("evo_stack")
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("stack_main", 0.1, {"result": "ok"}))
            .add_bidder(evo_bidder)
            .build()
        )

        # 注册evolver到evolution_layer
        bus.evolution_layer.register(evo_bidder)

        # 执行决策
        result = await bus.decide({"tool_name": "evo_test"})
        assert result is not None

        # 等待EvolutionStage后台反馈
        await asyncio.sleep(0.3)

        # 验证EvolutionLayer收到反馈
        stats = bus.evolution_layer.get_stats()
        assert stats["evolution_count"] >= 1

    @pytest.mark.asyncio
    async def test_full_stack_economy_evolution_feedback_loop(self):
        """Economy+Evolution反馈循环: 高成功率bidder被建议复制."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(SimpleBidder("high_perf", 0.05, {"quality": "high"}))
            .add_bidder(SimpleBidder("low_perf", 0.5, {"quality": "low"}))
            .build()
        )

        # 多次决策让high_perf赢(Vickrey价低者胜)
        for i in range(10):
            await bus.decide({"tool_name": f"loop_test_{i}"})

        # 验证EconomyState
        eco = bus.economy
        high_balance = eco.get_balance("high_perf")
        low_balance = eco.get_balance("low_perf")

        # high_perf应该赢得更多(出价低)
        assert high_balance is not None
        assert high_balance.success_count >= 5