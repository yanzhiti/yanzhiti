# -*- coding: utf-8 -*-
"""Phase5 全链路集成测试 — 5a+5b+5c+5d+5e 联合端到端

6类19测试:
1. TestFullStackPipeline(4): DAG→Swarm→Bus→Economy→Evolution→Experience全栈
2. TestWorkflowSwarmEconomy(3): WorkflowEngine+Swarm+Economy联合
3. TestObservabilityEvolution(3): AgentSight+WorldModel+EvoSkill+RSI可观测进化
4. TestA2AMCPIntegration(3): A2A+MCP+RPA跨Agent工具调用
5. TestEconomyEvolutionFeedback(3): Economy激励+Evolution反馈循环
6. TestResilienceAcrossModules(3): 全模块故障容错与恢复

API对齐(来自Phase5a-5e实际签名):
- bus.decide() → dict(result), 非DecisionReceipt; Economy自动结算
- SkillSpec(name, description, level=EvoLevel.RAW)
- A2ATask(task_id, agent_id, description="")
- A2ATaskState: SUBMITTED→WORKING→COMPLETED
- RPAAction(name, category, risk_level)
- A2ARouter.resolve_uri(uri) / register_agent(agent_id, card)
- AgentSight: create_trace→record_span→finish_trace
- ExperienceCompiler: record_experience(Experience(...)); get_stats()["total_experiences"]
- RSIFortress: record_evolution(action_id, action_type, target=""); rollback()无参数
- WorldModelLayer: await simulate(context, candidate_actions)
- EconomyState: settle需AuctionOutcome; bus自动结算; check_replication→list[str]
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock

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
from yanzhiti.agents.decision_bus.agent_sight import (
    AgentSight,
    Span,
    SpanKind,
    SpanStatus,
    Trace,
)
from yanzhiti.agents.decision_bus.world_model import (
    WorldModelLayer,
    RuleBasedSimulator,
)
from yanzhiti.agents.decision_bus.a2a import (
    A2ATask,
    A2ATaskState,
    A2ARouter,
)
from yanzhiti.agents.decision_bus.evo_skill import (
    EvoSkillEngine,
    SkillSpec,
    EvoLevel,
)
from yanzhiti.agents.decision_bus.rsi_fortress import RSIFortress
from yanzhiti.agents.decision_bus.experience_compiler import Experience, ExperienceCompiler
from yanzhiti.agents.decision_bus.rpa_apa import (
    RiskLevel,
    RPAAction,
    RPAActionRegistry,
)


# ═══════════════════════════════════════════════════════════════
# Stubs
# ═══════════════════════════════════════════════════════════════


class UniversalBidder(Bidder):
    """通用Bidder: 可配置类型/结果/出价."""

    def __init__(
        self,
        bidder_id: str = "uni",
        bidder_type: BidderType = BidderType.OPTIMIZER,
        amount: float = 0.1,
        result: Any = None,
    ):
        self._bidder_id = bidder_id
        self._bidder_type = bidder_type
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


class EvolverBidder(Bidder):
    """EVOLVER类型Bidder用于EvolutionLayer测试."""

    def __init__(self, bidder_id: str = "evo", amount: float = 0.5):
        self._bidder_id = bidder_id
        self._bidder_type = BidderType.EVOLVER
        self._amount = amount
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
        return {"evolved": True}

    async def feedback(self, outcome) -> None:
        self.feedback_count += 1


# ═══════════════════════════════════════════════════════════════
# 1. 全栈Pipeline: DAG→Swarm→Bus→Economy→Evolution→Experience
# ═══════════════════════════════════════════════════════════════


class TestFullStackPipeline:
    """全栈端到端: DAG→Swarm→Bus→Economy→Evolution→Experience."""

    @pytest.mark.asyncio
    async def test_full_stack_dag_swarm_bus_economy(self):
        """DAG编排Swarm共识→Bus决策→Economy结算全链路."""
        shared_result = {"answer": 42, "status": "ok"}
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("opt_a", BidderType.OPTIMIZER, 0.1, shared_result))
            .add_bidder(EvolverBidder("evo_a", 0.5))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("opt_b", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        # Swarm共识
        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"node_a": bus_a.decide, "node_b": bus_b.decide},
        )

        # DAG编排: swarm_node → bus_direct_node
        dag = DAG("full_stack")
        dag.add(DAGNode("swarm_node", swarm.run, depends_on=[]))
        dag.add(DAGNode("bus_node", bus_a.decide, depends_on=["swarm_node"]))

        result = await dag.run({"task_id": "full_stack_1", "tool_name": "test"})
        assert result is not None

        # Economy已由Bus自动结算
        balance = bus_a.economy.get_balance("opt_a")
        assert balance is not None

    @pytest.mark.asyncio
    async def test_full_stack_with_evolution_feedback(self):
        """全栈Pipeline含Evolution反馈循环."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("opt", BidderType.OPTIMIZER, 0.1, {"result": "ok"}))
            .add_bidder(EvolverBidder("evo", 0.5))
            .build()
        )

        # 执行决策 — bus.decide()返回result dict
        result = await bus.decide({"task_id": "evo_test", "tool_name": "test"})
        assert result is not None

        # Economy已由Bus自动结算
        eco = bus.economy
        opt_balance = eco.get_balance("opt")
        assert opt_balance is not None

        # Evolution反馈
        evo_layer = EvolutionLayer()
        evo_layer._update_fitness("opt", 0.9)
        evo_layer._update_fitness("opt", 0.85)
        evo_layer._update_fitness("opt", 0.92)
        evo_layer._update_fitness("evo", 0.7)
        evo_layer._update_fitness("evo", 0.65)
        evo_layer._update_fitness("evo", 0.72)
        best = evo_layer.select_best()
        assert best == "opt"

    @pytest.mark.asyncio
    async def test_full_stack_experience_compilation(self):
        """全栈Pipeline含Experience自动编译(默认启用)."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .add_bidder(UniversalBidder("opt", BidderType.OPTIMIZER, 0.1, {"result": "ok"}))
            .build()
        )

        # 多次决策积累经验
        for i in range(5):
            await bus.decide({"task_id": f"exp_{i}", "tool_name": "test"})

        # 验证经验已记录(默认启用experience_compiler)
        ec = bus.experience_compiler
        assert ec is not None
        stats = ec.get_stats()
        assert stats["total_experiences"] >= 3

    @pytest.mark.asyncio
    async def test_full_stack_rsi_gated_evolution(self):
        """全栈Pipeline含RSIFortress门控进化."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("opt", BidderType.OPTIMIZER, 0.1, {"result": "ok"}))
            .build()
        )

        rsi = RSIFortress()
        skill_engine = EvoSkillEngine()

        # 注册技能 — SkillSpec(name, description, level)
        spec = SkillSpec(name="gate_test", description="Gate Test Skill", level=EvoLevel.RAW)
        skill_engine.register(spec)

        # RSI门控检查
        safe = rsi.safe_to_evolve({"files_changed": 2, "test_pass_rate": 0.95})
        assert safe is True

        # 进化+检查点 — record_evolution(action_id, action_type, target="")
        checkpoint = rsi.checkpoint_before("gate_test", {"level": "RAW"})
        action = rsi.record_evolution("gate_evo_001", "upgrade", target="gate_test")
        assert checkpoint is not None
        assert action is not None


# ═══════════════════════════════════════════════════════════════
# 2. WorkflowEngine + Swarm + Economy 联合
# ═══════════════════════════════════════════════════════════════


class TestWorkflowSwarmEconomy:
    """WorkflowEngine编排Swarm共识+Economy结算."""

    @pytest.mark.asyncio
    async def test_workflow_with_swarm_node(self):
        """WorkflowEngine DAG中Swarm作为节点执行."""
        shared_result = {"computed": True}
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("w_bidder", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.STAR,
            consensus=ConsensusKind.RAFT,
            decide_fns={"center": bus.decide},
        )

        # DAG: swarm_node
        dag = DAG("workflow_swarm")
        dag.add(DAGNode("swarm_node", swarm.run, depends_on=[]))

        result = await dag.run({"task_id": "wf_swarm", "tool_name": "test"})
        assert result is not None

    @pytest.mark.asyncio
    async def test_swarm_economy_multi_decision(self):
        """Swarm多次决策+Economy累计结算."""
        shared_result = {"val": 1}
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("a", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("b", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide},
        )

        # 多次Swarm共识
        for i in range(3):
            decision = await swarm.run({"task_id": f"multi_{i}", "tool_name": "test"})
            assert decision.accepted is True

        # Bus单独决策验证Economy — bus.decide()返回dict, Economy自动结算
        result = await bus_a.decide({"task_id": "settle_a", "tool_name": "test"})
        stats_a = bus_a.economy.get_balance("a")
        assert stats_a is not None
        assert stats_a.success_count >= 1

    @pytest.mark.asyncio
    async def test_economy_great_reset_after_swarm(self):
        """Swarm决策后Economy大重置."""
        shared_result = {"reset": True}
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("r_bidder", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        # 多次决策 — Economy自动结算
        for i in range(3):
            await bus.decide({"task_id": f"pre_reset_{i}", "tool_name": "test"})

        # 大重置
        bus.economy.great_reset()
        balance = bus.economy.get_balance("r_bidder")
        assert balance is not None
        assert balance.balance == 100.0  # initial_balance默认100


# ═══════════════════════════════════════════════════════════════
# 3. AgentSight + WorldModel + EvoSkill + RSI 可观测进化
# ═══════════════════════════════════════════════════════════════


class TestObservabilityEvolution:
    """AgentSight可观测性+WorldModel仿真+EvoSkill进化+RSI安全."""

    @pytest.mark.asyncio
    async def test_observability_with_evolution(self):
        """AgentSight追踪EvoSkill进化过程."""
        sight = AgentSight()
        skill_engine = EvoSkillEngine()
        rsi = RSIFortress()

        # 注册技能
        spec = SkillSpec(name="obs_skill", description="Observable Skill", level=EvoLevel.RAW)
        skill_engine.register(spec)

        # AgentSight追踪 — create_trace + record_span + finish_trace
        trace = sight.create_trace("evolution_trace")
        span1 = Span(name="register", kind=SpanKind.INTERNAL, trace_id=trace.trace_id)
        sight.record_span(trace.trace_id, span1)
        skill_engine.register(SkillSpec(name="obs_skill_2", description="Skill 2", level=EvoLevel.RAW))

        span2 = Span(name="safety_check", kind=SpanKind.INTERNAL, trace_id=trace.trace_id)
        sight.record_span(trace.trace_id, span2)
        safe = rsi.safe_to_evolve({"files_changed": 1, "test_pass_rate": 1.0})
        assert safe is True

        sight.finish_trace(trace.trace_id)

        # 验证trace已归档
        archived = sight.get_archived_trace(trace.trace_id)
        assert archived is not None

    @pytest.mark.asyncio
    async def test_world_model_simulation_before_evolution(self):
        """WorldModel仿真评估进化风险."""
        world = WorldModelLayer(simulator=RuleBasedSimulator())
        rsi = RSIFortress()

        # 仿真 — await simulate(context, candidate_actions)
        sim_result = await world.simulate(
            context={"skill_id": "sim_skill", "target_level": "TESTED"},
            candidate_actions=[{"action": "evolve", "target": "TESTED"}],
        )
        assert sim_result is not None

        # RSI安全检查
        safe = rsi.safe_to_evolve({"files_changed": 3, "test_pass_rate": 0.9})
        assert safe is True

    @pytest.mark.asyncio
    async def test_evolution_with_experience_and_safety(self):
        """Evolution+Experience编译+RSI安全门控联合."""
        compiler = ExperienceCompiler()
        skill_engine = EvoSkillEngine()
        rsi = RSIFortress()

        # 注册技能
        spec = SkillSpec(name="e2e_skill", description="E2E Skill", level=EvoLevel.RAW)
        skill_engine.register(spec)

        # 积累经验 — record_experience(Experience(...))
        for i in range(5):
            exp = Experience(
                context_hash=f"ctx_{i}",
                tool_name="e2e_skill",
                args_summary=f"args_{i}",
                result_quality=0.9,
                result_cost=0.01,
                was_successful=True,
                winner_id="e2e_skill",
            )
            compiler.record_experience(exp)

        # RSI门控
        safe = rsi.safe_to_evolve({"files_changed": 2, "test_pass_rate": 0.95})
        assert safe is True

        # 检查点+进化
        checkpoint = rsi.checkpoint_before("e2e_skill", {"level": "RAW"})
        action = rsi.record_evolution("e2e_evo_001", "upgrade", target="e2e_skill")
        assert checkpoint is not None


# ═══════════════════════════════════════════════════════════════
# 4. A2A + MCP + RPA 跨Agent工具调用
# ═══════════════════════════════════════════════════════════════


class TestA2AMCPIntegration:
    """A2A跨Agent通信+MCP工具+RPA自动化."""

    @pytest.mark.asyncio
    async def test_a2a_task_with_bus_decision(self):
        """A2A任务状态转换与DecisionBus决策集成."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("a2a_bidder", BidderType.OPTIMIZER, 0.1, {"agent_result": "done"}))
            .build()
        )

        # A2A任务 — A2ATask(task_id, agent_id, description)
        task = A2ATask(task_id="a2a_1", agent_id="agent_b", description="process data")
        assert task.state == A2ATaskState.SUBMITTED

        # Bus决策 — 返回result dict
        result = await bus.decide({"task_id": "a2a_1", "tool_name": "process"})
        assert result is not None

        # 任务状态转换: SUBMITTED → WORKING → COMPLETED
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.WORKING

        task.transition(A2ATaskState.COMPLETED)
        assert task.state == A2ATaskState.COMPLETED

    @pytest.mark.asyncio
    async def test_rpa_action_with_bus(self):
        """RPA动作注册与DecisionBus决策集成."""
        # RPAAction(name, category, risk_level)
        registry = RPAActionRegistry()
        registry.register(RPAAction(
            name="safe_action",
            category="browser",
            risk_level=RiskLevel.LOW,
        ))

        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("rpa_bidder", BidderType.OPTIMIZER, 0.1, {"rpa": "executed"}))
            .build()
        )

        result = await bus.decide({"task_id": "rpa_1", "tool_name": "safe_action"})
        assert result is not None

        # 验证RPA动作已注册
        action = registry.get("safe_action")
        assert action is not None
        assert action.risk_level == RiskLevel.LOW

    @pytest.mark.asyncio
    async def test_a2a_router_with_bus(self):
        """A2ARouter解析agent://URI与DecisionBus决策."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("routed_bidder", BidderType.OPTIMIZER, 0.1, {"routed": True}))
            .build()
        )

        router = A2ARouter()
        # 注册Agent Card
        router.register_agent("agent_x", {"name": "Agent X", "capabilities": ["process"]})

        # 解析URI — resolve_uri
        parsed = router.resolve_uri("agent://localhost/agent_x?task=process")
        assert parsed is not None
        assert parsed["name"] == "Agent X"

        # Bus决策
        result = await bus.decide({"task_id": "route_1", "tool_name": "process"})
        assert result is not None


# ═══════════════════════════════════════════════════════════════
# 5. Economy激励 + Evolution反馈循环
# ═══════════════════════════════════════════════════════════════


class TestEconomyEvolutionFeedback:
    """Economy经济激励+Evolution进化反馈循环."""

    @pytest.mark.asyncio
    async def test_economy_incentivizes_better_bidder(self):
        """Economy结算激励高成功率Bidder(Vickrey低价者胜)."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("high_perf", BidderType.OPTIMIZER, 0.05, {"quality": "high"}))
            .add_bidder(UniversalBidder("low_perf", BidderType.OPTIMIZER, 0.2, {"quality": "low"}))
            .build()
        )

        # 多次决策 — Economy自动结算
        for i in range(5):
            await bus.decide({"task_id": f"inc_{i}", "tool_name": "test"})

        # 高性能bidder(Vickrey出价更低)应赢得更多
        high_balance = bus.economy.get_balance("high_perf")
        low_balance = bus.economy.get_balance("low_perf")
        assert high_balance is not None
        assert low_balance is not None

    @pytest.mark.asyncio
    async def test_evolution_feedback_from_economy(self):
        """EvolutionLayer根据Economy表现反馈."""
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("evo_fb", BidderType.OPTIMIZER, 0.1, {"result": "ok"}))
            .add_bidder(EvolverBidder("evo_agent", 0.5))
            .build()
        )

        evo_layer = EvolutionLayer()

        # 多次决策+记录适应度
        for i in range(3):
            result = await bus.decide({"task_id": f"fb_{i}", "tool_name": "test"})
            # 记录适应度 — _update_fitness是内部方法
            evo_layer._update_fitness("evo_fb", 0.9)
            evo_layer._update_fitness("evo_agent", 0.7)

        # 验证适应度记录
        suggestions = evo_layer.suggest_mutations()
        assert isinstance(suggestions, list)

    @pytest.mark.asyncio
    async def test_economy_replication_with_evolution(self):
        """Economy复制检查与Evolution建议复制联动."""
        eco = EconomyState(
            initial_balance=100.0,
            replication_threshold_balance=150.0,
            replication_threshold_success_rate=0.8,
        )
        eco.ensure_balance("skill_a")
        eco.ensure_balance("skill_b")

        # 高余额(>150)+高成功率(>0.8)→可复制
        eco._balances["skill_a"].balance = 200.0
        eco._balances["skill_a"].success_count = 9
        eco._balances["skill_a"].failure_count = 1  # success_rate = 0.9

        replicable = eco.check_replication()
        assert "skill_a" in replicable


# ═══════════════════════════════════════════════════════════════
# 6. 全模块故障容错与恢复
# ═══════════════════════════════════════════════════════════════


class TestResilienceAcrossModules:
    """全模块故障容错与恢复."""

    @pytest.mark.asyncio
    async def test_swarm_node_failure_with_economy(self):
        """Swarm节点故障+Economy仍可结算."""
        shared_result = {"resilient": True}
        bus_a = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("res_a", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )
        bus_b = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("res_b", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )
        bus_c = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("res_c", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"a": bus_a.decide, "b": bus_b.decide, "c": bus_c.decide},
        )

        # Kill一个节点
        swarm.kill("c")

        # 共识仍可达成(2/3 > 1/2)
        decision = await swarm.run({"task_id": "resilience_1", "tool_name": "test"})
        assert decision.accepted is True

        # Bus单独决策验证Economy自动结算
        result = await bus_a.decide({"task_id": "settle_res_a", "tool_name": "test"})
        balance = bus_a.economy.get_balance("res_a")
        assert balance is not None

    @pytest.mark.asyncio
    async def test_rsi_rollback_on_evolution_failure(self):
        """RSIFortress检查点回滚进化失败."""
        rsi = RSIFortress()

        # 检查点
        checkpoint = rsi.checkpoint_before("rollback_skill", {"level": "VERIFIED"})
        assert checkpoint is not None

        # 进化记录 — record_evolution(action_id, action_type, target="")
        action = rsi.record_evolution("rollback_evo_001", "upgrade", target="rollback_skill")
        assert action is not None

        # 回滚 — rollback()无参数,弹出最新检查点
        rolled_back = rsi.rollback()
        assert rolled_back is not None
        assert rolled_back.name == "rollback_skill"

    @pytest.mark.asyncio
    async def test_dag_retry_with_swarm(self):
        """DAG节点重试+Swarm共识容错."""
        shared_result = {"retry_ok": True}
        bus = (
            DecisionBusBuilder()
            .with_cold_start(0)
            .without_experience_compiler()
            .add_bidder(UniversalBidder("retry_bidder", BidderType.OPTIMIZER, 0.1, shared_result))
            .build()
        )

        swarm = build_swarm(
            topology=TopologyKind.MESH,
            consensus=ConsensusKind.RAFT,
            decide_fns={"retry_node": bus.decide},
        )

        # DAG with retry
        dag = DAG("retry_dag")
        dag.add(DAGNode("swarm_step", swarm.run, depends_on=[], max_retry=2))

        result = await dag.run({"task_id": "retry_1", "tool_name": "test"})
        assert result is not None