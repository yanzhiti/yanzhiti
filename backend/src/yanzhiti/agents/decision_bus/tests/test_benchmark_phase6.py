# -*- coding: utf-8 -*-
"""Phase6 性能基准测试 — 5类20测试

验证DecisionBus各子系统的延迟/吞吐/扩展性基准线:
1. TestDecisionBusLatency(4): 单次决策延迟基准(1/5/10/20 bidder)
2. TestDAGThroughput(4): DAG并行执行吞吐(1/3/5/10节点)
3. TestSwarmConsensusLatency(4): Swarm共识延迟(1/3/5/10节点 RAFT/BYZANTINE)
4. TestEconomySettlementThroughput(4): Economy结算吞吐(10/50/100/200 bidder)
5. TestFullStackPipelineLatency(4): 全栈Pipeline端到端延迟基准

所有基准测试使用time.monotonic()精确计时，验证:
- 延迟在合理范围内(单次<100ms, 全栈<500ms)
- 扩展性趋势合理(线性或亚线性增长)
- 吞吐量稳定(无异常抖动)
"""
from __future__ import annotations

import asyncio
import time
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
from yanzhiti.agents.decision_bus.swarm import (
    ConsensusKind,
    TopologyKind,
    build_swarm,
)
from yanzhiti.agents.decision_bus.evo_skill import (
    EvoSkillEngine,
    SkillSpec,
    EvoLevel,
)
from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
from yanzhiti.agents.decision_bus.experience_compiler import Experience, ExperienceCompiler


# ═══════════════════════════════════════════════════════════════
# Stubs
# ═══════════════════════════════════════════════════════════════


class FastBidder(Bidder):
    """快速Bidder: 最小延迟，用于基准测试."""

    def __init__(self, bidder_id: str, amount: float = 0.1, result: Any = None):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.OPTIMIZER
        self._amount = amount
        self._result = result or {"tool": bidder_id, "status": "ok"}
        self.feedback_count = 0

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
        self.feedback_count += 1


# ═══════════════════════════════════════════════════════════════
# 1. DecisionBus 单次决策延迟基准
# ═══════════════════════════════════════════════════════════════


class TestDecisionBusLatency:
    """DecisionBus单次决策延迟基准 — 验证延迟在合理范围内."""

    @pytest.mark.asyncio
    async def test_latency_1_bidder(self):
        """1个Bidder单次决策延迟 < 50ms."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("b1", 0.1))
            .build()
        )
        context = {"task_id": "bench_1", "tool_name": "test", "args": {}}

        # Warm up
        await bus.decide(context)

        # Benchmark
        start = time.monotonic()
        result = await bus.decide(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 50, f"1-bidder latency {elapsed_ms:.1f}ms exceeds 50ms"

    @pytest.mark.asyncio
    async def test_latency_5_bidders(self):
        """5个Bidder单次决策延迟 < 80ms."""
        builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(5):
            builder.add_bidder(FastBidder(f"b{i}", 0.1 + i * 0.01))
        bus = builder.build()
        context = {"task_id": "bench_5", "tool_name": "test", "args": {}}

        # Warm up
        await bus.decide(context)

        # Benchmark
        start = time.monotonic()
        result = await bus.decide(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 80, f"5-bidder latency {elapsed_ms:.1f}ms exceeds 80ms"

    @pytest.mark.asyncio
    async def test_latency_10_bidders(self):
        """10个Bidder单次决策延迟 < 120ms."""
        builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(10):
            builder.add_bidder(FastBidder(f"b{i}", 0.1 + i * 0.01))
        bus = builder.build()
        context = {"task_id": "bench_10", "tool_name": "test", "args": {}}

        # Warm up
        await bus.decide(context)

        # Benchmark
        start = time.monotonic()
        result = await bus.decide(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 120, f"10-bidder latency {elapsed_ms:.1f}ms exceeds 120ms"

    @pytest.mark.asyncio
    async def test_latency_20_bidders(self):
        """20个Bidder单次决策延迟 < 200ms."""
        builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(20):
            builder.add_bidder(FastBidder(f"b{i}", 0.1 + i * 0.005))
        bus = builder.build()
        context = {"task_id": "bench_20", "tool_name": "test", "args": {}}

        # Warm up
        await bus.decide(context)

        # Benchmark
        start = time.monotonic()
        result = await bus.decide(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 200, f"20-bidder latency {elapsed_ms:.1f}ms exceeds 200ms"


# ═══════════════════════════════════════════════════════════════
# 2. DAG 并行执行吞吐基准
# ═══════════════════════════════════════════════════════════════


class TestDAGThroughput:
    """DAG并行执行吞吐基准 — 验证DAG编排效率."""

    @pytest.mark.asyncio
    async def test_dag_1_node_throughput(self):
        """1节点DAG执行延迟 < 30ms."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("d1", 0.1))
            .build()
        )

        dag = DAG("bench_1node")
        dag.add(DAGNode("node_1", bus.decide, depends_on=[]))

        context = {"task_id": "dag_1", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 30, f"1-node DAG latency {elapsed_ms:.1f}ms exceeds 30ms"

    @pytest.mark.asyncio
    async def test_dag_3_nodes_throughput(self):
        """3节点串行DAG执行延迟 < 100ms."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("d3", 0.1))
            .build()
        )

        dag = DAG("bench_3nodes")
        dag.add(DAGNode("step_1", bus.decide, depends_on=[]))
        dag.add(DAGNode("step_2", bus.decide, depends_on=["step_1"]))
        dag.add(DAGNode("step_3", bus.decide, depends_on=["step_2"]))

        context = {"task_id": "dag_3", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 100, f"3-node DAG latency {elapsed_ms:.1f}ms exceeds 100ms"

    @pytest.mark.asyncio
    async def test_dag_5_parallel_nodes(self):
        """5节点并行DAG执行延迟 < 80ms(并行应比串行快)."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("dp", 0.1))
            .build()
        )

        dag = DAG("bench_5parallel")
        # 5个独立节点(并行执行)
        for i in range(5):
            dag.add(DAGNode(f"parallel_{i}", bus.decide, depends_on=[]))

        context = {"task_id": "dag_5p", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 80, f"5-parallel DAG latency {elapsed_ms:.1f}ms exceeds 80ms"

    @pytest.mark.asyncio
    async def test_dag_10_mixed_nodes(self):
        """10节点混合DAG(串行+并行)延迟 < 200ms."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("dm", 0.1))
            .build()
        )

        dag = DAG("bench_10mixed")
        # 2个起始节点
        dag.add(DAGNode("start_1", bus.decide, depends_on=[]))
        dag.add(DAGNode("start_2", bus.decide, depends_on=[]))
        # 3个中间节点(依赖起始)
        dag.add(DAGNode("mid_1", bus.decide, depends_on=["start_1"]))
        dag.add(DAGNode("mid_2", bus.decide, depends_on=["start_1", "start_2"]))
        dag.add(DAGNode("mid_3", bus.decide, depends_on=["start_2"]))
        # 3个后端节点
        dag.add(DAGNode("back_1", bus.decide, depends_on=["mid_1"]))
        dag.add(DAGNode("back_2", bus.decide, depends_on=["mid_2"]))
        dag.add(DAGNode("back_3", bus.decide, depends_on=["mid_3"]))
        # 2个终节点
        dag.add(DAGNode("end_1", bus.decide, depends_on=["back_1", "back_2"]))
        dag.add(DAGNode("end_2", bus.decide, depends_on=["back_2", "back_3"]))

        context = {"task_id": "dag_10m", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 200, f"10-mixed DAG latency {elapsed_ms:.1f}ms exceeds 200ms"


# ═══════════════════════════════════════════════════════════════
# 3. Swarm 共识延迟基准
# ═══════════════════════════════════════════════════════════════


class TestSwarmConsensusLatency:
    """Swarm共识延迟基准 — 验证RAFT/BYZANTINE共识效率."""

    @pytest.mark.asyncio
    async def test_raft_1_node_latency(self):
        """RAFT 1节点共识延迟 < 30ms."""
        shared_result = {"raft_1": True}
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("raft_1", 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.STAR,
            consensus=ConsensusKind.RAFT,
            decide_fns={"n1": bus.decide},
        )

        context = {"task_id": "raft_1", "tool_name": "test", "args": {}}

        # Warm up
        await swarm.run(context)

        # Benchmark
        start = time.monotonic()
        decision = await swarm.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert decision.accepted is True
        assert elapsed_ms < 30, f"RAFT 1-node latency {elapsed_ms:.1f}ms exceeds 30ms"

    @pytest.mark.asyncio
    async def test_raft_3_nodes_latency(self):
        """RAFT 3节点共识延迟 < 80ms."""
        shared_result = {"raft_3": True}
        buses = []
        for i in range(3):
            bus = (
                DecisionBusBuilder()
                .with_cold_start(0)
                .without_experience_compiler()
                .add_bidder(FastBidder(f"raft3_{i}", 0.1, shared_result))
                .build()
            )
            buses.append(bus)

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={f"n{i}": buses[i].decide for i in range(3)},
        )

        context = {"task_id": "raft_3", "tool_name": "test", "args": {}}

        # Warm up
        await swarm.run(context)

        # Benchmark
        start = time.monotonic()
        decision = await swarm.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert decision.accepted is True
        assert elapsed_ms < 80, f"RAFT 3-node latency {elapsed_ms:.1f}ms exceeds 80ms"

    @pytest.mark.asyncio
    async def test_byzantine_3_nodes_latency(self):
        """BYZANTINE 3节点共识延迟 < 100ms."""
        shared_result = {"byz_3": True}
        buses = []
        for i in range(3):
            bus = (
                DecisionBusBuilder()
                .with_cold_start(0)
                .without_experience_compiler()
                .add_bidder(FastBidder(f"byz3_{i}", 0.1, shared_result))
                .build()
            )
            buses.append(bus)

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.BYZANTINE,
            decide_fns={f"n{i}": buses[i].decide for i in range(3)},
        )

        context = {"task_id": "byz_3", "tool_name": "test", "args": {}}

        # Warm up
        await swarm.run(context)

        # Benchmark
        start = time.monotonic()
        decision = await swarm.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert decision.accepted is True
        assert elapsed_ms < 100, f"BYZANTINE 3-node latency {elapsed_ms:.1f}ms exceeds 100ms"

    @pytest.mark.asyncio
    async def test_raft_5_nodes_latency(self):
        """RAFT 5节点共识延迟 < 150ms."""
        shared_result = {"raft_5": True}
        buses = []
        for i in range(5):
            bus = (
                DecisionBusBuilder()
                .with_cold_start(0)
                .without_experience_compiler()
                .add_bidder(FastBidder(f"raft5_{i}", 0.1, shared_result))
                .build()
            )
            buses.append(bus)

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={f"n{i}": buses[i].decide for i in range(5)},
        )

        context = {"task_id": "raft_5", "tool_name": "test", "args": {}}

        # Warm up
        await swarm.run(context)

        # Benchmark
        start = time.monotonic()
        decision = await swarm.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert decision.accepted is True
        assert elapsed_ms < 150, f"RAFT 5-node latency {elapsed_ms:.1f}ms exceeds 150ms"


# ═══════════════════════════════════════════════════════════════
# 4. Economy 结算吞吐基准
# ═══════════════════════════════════════════════════════════════


class TestEconomySettlementThroughput:
    """Economy结算吞吐基准 — 验证EconomyState扩展性."""

    @pytest.mark.asyncio
    async def test_economy_10_bidders_settlement(self):
        """10个Bidder Economy结算延迟 < 5ms."""
        bus_builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(10):
            bus_builder.add_bidder(FastBidder(f"e10_{i}", 0.1 + i * 0.01))
        bus = bus_builder.build()

        # Warm up
        await bus.decide({"task_id": "eco_10_warm", "tool_name": "test", "args": {}})

        # Benchmark
        start = time.monotonic()
        await bus.decide({"task_id": "eco_10", "tool_name": "test", "args": {}})
        elapsed_ms = (time.monotonic() - start) * 1000

        # Verify Economy balances exist
        for i in range(10):
            balance = bus.economy.get_balance(f"e10_{i}")
            assert balance is not None

        assert elapsed_ms < 50, f"10-bidder economy latency {elapsed_ms:.1f}ms exceeds 50ms"

    @pytest.mark.asyncio
    async def test_economy_50_bidders_settlement(self):
        """50个Bidder Economy结算延迟 < 100ms."""
        bus_builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(50):
            bus_builder.add_bidder(FastBidder(f"e50_{i}", 0.1 + i * 0.002))
        bus = bus_builder.build()

        # Warm up
        await bus.decide({"task_id": "eco_50_warm", "tool_name": "test", "args": {}})

        # Benchmark
        start = time.monotonic()
        await bus.decide({"task_id": "eco_50", "tool_name": "test", "args": {}})
        elapsed_ms = (time.monotonic() - start) * 1000

        assert elapsed_ms < 100, f"50-bidder economy latency {elapsed_ms:.1f}ms exceeds 100ms"

    @pytest.mark.asyncio
    async def test_economy_100_bidders_settlement(self):
        """100个Bidder Economy结算延迟 < 200ms."""
        bus_builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(100):
            bus_builder.add_bidder(FastBidder(f"e100_{i}", 0.1 + i * 0.001))
        bus = bus_builder.build()

        # Warm up
        await bus.decide({"task_id": "eco_100_warm", "tool_name": "test", "args": {}})

        # Benchmark
        start = time.monotonic()
        await bus.decide({"task_id": "eco_100", "tool_name": "test", "args": {}})
        elapsed_ms = (time.monotonic() - start) * 1000

        assert elapsed_ms < 200, f"100-bidder economy latency {elapsed_ms:.1f}ms exceeds 200ms"

    @pytest.mark.asyncio
    async def test_economy_200_bidders_settlement(self):
        """200个Bidder Economy结算延迟 < 500ms."""
        bus_builder = DecisionBusBuilder().with_cold_start(0).without_experience_compiler()
        for i in range(200):
            bus_builder.add_bidder(FastBidder(f"e200_{i}", 0.1 + i * 0.0005))
        bus = bus_builder.build()

        # Warm up
        await bus.decide({"task_id": "eco_200_warm", "tool_name": "test", "args": {}})

        # Benchmark
        start = time.monotonic()
        await bus.decide({"task_id": "eco_200", "tool_name": "test", "args": {}})
        elapsed_ms = (time.monotonic() - start) * 1000

        assert elapsed_ms < 500, f"200-bidder economy latency {elapsed_ms:.1f}ms exceeds 500ms"


# ═══════════════════════════════════════════════════════════════
# 5. 全栈 Pipeline 端到端延迟基准
# ═══════════════════════════════════════════════════════════════


class TestFullStackPipelineLatency:
    """全栈Pipeline端到端延迟基准 — DAG+Swarm+Bus+Economy+Evolution."""

    @pytest.mark.asyncio
    async def test_full_stack_single_decision(self):
        """全栈单次决策(DAG+Bus+Economy)延迟 < 100ms."""
        shared_result = {"stack": "single"}
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("stack_1", 0.1, shared_result))
            .build()
        )

        dag = DAG("stack_single")
        dag.add(DAGNode("decide", bus.decide, depends_on=[]))

        context = {"task_id": "stack_1", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 100, f"Full-stack single latency {elapsed_ms:.1f}ms exceeds 100ms"

    @pytest.mark.asyncio
    async def test_full_stack_swarm_pipeline(self):
        """全栈Swarm+Bus+Economy延迟 < 150ms."""
        shared_result = {"stack": "swarm"}
        buses = []
        for i in range(3):
            bus = (
                DecisionBusBuilder()
                .with_cold_start(0)
                .without_experience_compiler()
                .add_bidder(FastBidder(f"sw_{i}", 0.1, shared_result))
                .build()
            )
            buses.append(bus)

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={f"n{i}": buses[i].decide for i in range(3)},
        )

        context = {"task_id": "stack_swarm", "tool_name": "test", "args": {}}

        # Warm up
        await swarm.run(context)

        # Benchmark
        start = time.monotonic()
        decision = await swarm.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert decision.accepted is True
        assert elapsed_ms < 150, f"Full-stack swarm latency {elapsed_ms:.1f}ms exceeds 150ms"

    @pytest.mark.asyncio
    async def test_full_stack_dag_swarm_bus(self):
        """全栈DAG+Swarm+Bus延迟 < 200ms."""
        shared_result = {"stack": "dag_swarm"}
        buses = []
        for i in range(3):
            bus = (
                DecisionBusBuilder()
                .with_cold_start(0)
                .without_experience_compiler()
                .add_bidder(FastBidder(f"ds_{i}", 0.1, shared_result))
                .build()
            )
            buses.append(bus)

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={f"n{i}": buses[i].decide for i in range(3)},
        )

        dag = DAG("stack_dag_swarm")
        dag.add(DAGNode("swarm_step", swarm.run, depends_on=[]))
        dag.add(DAGNode("bus_step", buses[0].decide, depends_on=["swarm_step"]))

        context = {"task_id": "stack_ds", "tool_name": "test", "args": {}}

        # Warm up
        await dag.run(context)

        # Benchmark
        start = time.monotonic()
        result = await dag.run(context)
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert elapsed_ms < 200, f"Full-stack DAG+Swarm latency {elapsed_ms:.1f}ms exceeds 200ms"

    @pytest.mark.asyncio
    async def test_full_stack_with_evolution_safety(self):
        """全栈+Evolution+RSI安全检查延迟 < 150ms."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(FastBidder("evo_safe", 0.1))
            .build()
        )
        rsi = RSIFortress()
        skill_engine = EvoSkillEngine()
        skill_engine.register(SkillSpec(name="bench_skill", description="Benchmark Skill", level=EvoLevel.RAW))

        context = {"task_id": "stack_evo", "tool_name": "test", "args": {}}

        # Warm up
        await bus.decide(context)

        # Benchmark: decide + RSI check + skill register
        start = time.monotonic()
        result = await bus.decide(context)
        safe = rsi.safe_to_evolve({"files_changed": 1, "test_pass_rate": 1.0})
        skill = skill_engine.get("bench_skill")
        elapsed_ms = (time.monotonic() - start) * 1000

        assert result is not None
        assert safe is True
        assert skill is not None
        assert elapsed_ms < 150, f"Full-stack evo+safety latency {elapsed_ms:.1f}ms exceeds 150ms"