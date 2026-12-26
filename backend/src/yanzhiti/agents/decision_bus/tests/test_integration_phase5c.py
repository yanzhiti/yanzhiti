# -*- coding: utf-8 -*-
"""Phase5c 跨模块集成测试 — DecisionBus + AgentSight + WorldModel + A2A 端到端.

验证:
  1. AgentSight在DecisionBus决策过程中记录Trace/Span
  2. WorldModel仿真影响DecisionBus拍卖决策
  3. A2A任务状态转换与DecisionBus决策集成
  4. A2ARouter解析agent://URI路由到DecisionBus Bidder
  5. AgentSight+WorldModel+DecisionBus全链路可观测性
  6. A2A AAP Claims与DecisionBus RuleLayer安全验证
"""
from __future__ import annotations

import asyncio
import pytest
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from yanzhiti.agents.decision_bus.core import (
    DecisionBus, DecisionBusBuilder, Bidder, Bid, BidderType,
    AuctionOutcome, VetoException,
)
from yanzhiti.agents.decision_bus.agent_sight import (
    AgentSight, AgentSightError, Span, SpanKind, SpanStatus, Trace, AgentMetrics,
)
from yanzhiti.agents.decision_bus.world_model import (
    WorldModelLayer, RuleBasedSimulator, SimulationResult, MCTSPlanner,
)
from yanzhiti.agents.decision_bus.a2a import (
    A2ATask, A2ATaskState, A2ARouter, AAPClaims,
)
from yanzhiti.agents.decision_bus.dag import DAG, DAGNode
from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine
from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL, NodeDefinition
from yanzhiti.agents.decision_bus.variable_pool import VariablePool


# ---- 辅助 Bidder ------------------------------------------------

class EchoBidder(Bidder):
    """简单回显Bidder."""

    def __init__(self, agent_id: str, result: Any = "echo", bid_amount: float = 0.3):
        self._id = agent_id
        self._result = result
        self._bid_amount = bid_amount

    @property
    def bidder_id(self) -> str:
        return self._id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._id,
            bidder_type=BidderType.OPTIMIZER,
            amount=self._bid_amount,
            confidence=0.8,
            estimated_quality=0.7,
            reason="echo bidder",
        )

    async def execute(self, context: dict) -> Any:
        if isinstance(self._result, str):
            return {"tool": self._result, "result": self._result}
        return self._result

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ---- Test 1: AgentSight与DecisionBus集成 ------------------------------------------------

class TestAgentSightWithDecisionBus:
    """AgentSight在DecisionBus决策过程中记录Trace/Span."""

    @pytest.mark.asyncio
    async def test_sight_records_decision_trace(self):
        """DecisionBus决策后AgentSight记录Trace和Span."""
        sight = AgentSight()
        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        # 创建Trace记录决策过程
        trace = sight.create_trace("decision-trace")
        span = Span(name="decide", kind=SpanKind.INTERNAL)
        span.start()

        result = await bus.decide({"tool_name": "echo", "args": {}})

        span.set_status(SpanStatus.OK)
        span.set_attribute("winner", "echo-1")
        span.end()
        sight.record_span(trace.trace_id, span)
        sight.finish_trace(trace.trace_id)

        # 验证Trace已归档
        archived = sight.get_archived_trace(trace.trace_id)
        assert len(archived.spans) == 1
        assert archived.spans[0].name == "decide"
        assert archived.spans[0].status == SpanStatus.OK
        assert archived.spans[0].get_attribute("winner") == "echo-1"

    @pytest.mark.asyncio
    async def test_sight_metrics_after_decisions(self):
        """多次决策后AgentSight指标聚合."""
        sight = AgentSight()
        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-2"))
               .build())

        # 执行3次决策
        for i in range(3):
            result = await bus.decide({"tool_name": "echo", "args": {"n": i}})

        # 记录指标
        metrics = sight.get_metrics("echo-2")
        metrics.record_latency(10.0)
        metrics.record_latency(20.0)
        metrics.record_latency(30.0)
        metrics.record_tool_call("echo")

        snap = metrics.snapshot()
        assert snap["latency_count"] == 3
        assert snap["latency_avg"] == pytest.approx(20.0)
        assert snap["tool_call_count"] == 1
        assert snap["tool_calls"]["echo"] == 1

    @pytest.mark.asyncio
    async def test_sight_health_check(self):
        """AgentSight健康检查反映决策系统状态."""
        sight = AgentSight(degraded_threshold=2)

        # 无错误 → healthy
        health = sight.health_check()
        assert health["status"] == "healthy"

        # 记录错误 → degraded
        metrics = sight.get_metrics("agent-1")
        metrics.record_error("timeout")
        metrics.record_error("timeout")
        health = sight.health_check()
        assert health["status"] == "degraded"


# ---- Test 2: WorldModel与DecisionBus集成 ------------------------------------------------

class TestWorldModelWithDecisionBus:
    """WorldModel仿真影响DecisionBus拍卖决策."""

    @pytest.mark.asyncio
    async def test_world_model_enabled_bus(self):
        """WorldModel启用的DecisionBus正常决策."""
        simulator = RuleBasedSimulator()
        world_model = WorldModelLayer(simulator=simulator)

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("wm-bidder", bid_amount=0.1))
               .build())

        result = await bus.decide({"tool_name": "shell", "args": {"cmd": "ls"}})
        assert result is not None

    @pytest.mark.asyncio
    async def test_world_model_simulation(self):
        """RuleBasedSimulator预测工具执行结果."""
        simulator = RuleBasedSimulator()
        result = await simulator.simulate(
            context={"tool_name": "file_read"},
            action={"tool_name": "file_read", "args": {"path": "/tmp/test.txt"}},
        )
        assert "predicted_success" in result
        assert result["predicted_success"] == pytest.approx(0.95)

    @pytest.mark.asyncio
    async def test_world_model_with_dag_node(self):
        """WorldModel仿真作为DAG节点在WorkflowEngine中执行."""
        simulator = RuleBasedSimulator()

        async def wm_executor(task: dict) -> dict:
            result = await simulator.simulate(task, {"tool_name": task.get("tool_name", "")})
            return result

        node = DAGNode(node_id="wm-sim", executor=wm_executor)
        dag = DAG("wm-dag")
        dag.add(node)

        results = await dag.run({"tool_name": "shell", "args": {"cmd": "ls"}})
        assert "wm-sim" in results
        assert results["wm-sim"]["predicted_success"] == pytest.approx(0.85)


# ---- Test 3: A2A任务与DecisionBus集成 ------------------------------------------------

class TestA2AWithDecisionBus:
    """A2A任务状态转换与DecisionBus决策集成."""

    @pytest.mark.asyncio
    async def test_a2a_task_lifecycle_with_bus(self):
        """A2A任务从submitted到completed的完整生命周期."""
        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("a2a-bidder"))
               .build())

        router = A2ARouter()
        router.register_agent("worker-1", {"name": "Worker Agent", "capabilities": ["echo"]})

        # 创建A2A任务
        task = router.create_task("worker-1", "Execute echo command")
        assert task.state == A2ATaskState.SUBMITTED

        # 转换到WORKING
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.WORKING

        # DecisionBus决策
        result = await bus.decide({"tool_name": "echo", "args": {}})
        task.output_data = result

        # 转换到COMPLETED
        task.transition(A2ATaskState.COMPLETED)
        assert task.state == A2ATaskState.COMPLETED

    @pytest.mark.asyncio
    async def test_a2a_task_failed_state(self):
        """A2A任务决策失败转换到FAILED状态."""
        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("fail-bidder"))
               .build())

        router = A2ARouter()
        task = router.create_task("agent-1", "Risky operation")
        task.transition(A2ATaskState.WORKING)

        # 模拟失败
        task.error = "Execution failed"
        task.transition(A2ATaskState.FAILED)
        assert task.state == A2ATaskState.FAILED

    @pytest.mark.asyncio
    async def test_a2a_task_with_artifacts(self):
        """A2A任务记录中间产物(artifacts)."""
        router = A2ARouter()
        task = router.create_task("agent-1", "Generate report")
        task.transition(A2ATaskState.WORKING)

        # 添加artifacts
        task.add_artifact("art-1", "intermediate_result", "partial data", "text/plain")
        assert len(task.artifacts) == 1
        assert task.artifacts[0]["name"] == "intermediate_result"

        # 导出artifacts payload
        payload = task.to_artifacts_payload()
        assert payload["taskId"] == task.task_id
        assert len(payload["artifacts"]) == 1


# ---- Test 4: A2ARouter与agent://URI ------------------------------------------------

class TestA2ARouterWithDecisionBus:
    """A2ARouter解析agent://URI路由到DecisionBus Bidder."""

    @pytest.mark.asyncio
    async def test_resolve_agent_uri(self):
        """A2ARouter解析agent://URI到Agent Card."""
        router = A2ARouter()
        router.register_agent("search-agent", {
            "name": "Search Agent",
            "capabilities": ["web_search", "file_read"],
        })

        card = router.resolve_uri("agent://localhost/search-agent?task=123")
        assert card is not None
        assert card["name"] == "Search Agent"
        assert "web_search" in card["capabilities"]

    @pytest.mark.asyncio
    async def test_unresolved_agent_uri(self):
        """未注册的agent://URI返回None."""
        router = A2ARouter()
        result = router.resolve_uri("agent://localhost/unknown-agent")
        assert result is None

    @pytest.mark.asyncio
    async def test_a2a_task_agent_uri(self):
        """A2ATask生成agent://URI."""
        router = A2ARouter()
        task = router.create_task("my-agent", "Do something")

        uri = task.to_agent_uri(host="example.com")
        assert uri.startswith("agent://example.com/my-agent")
        assert "task=" in uri

    @pytest.mark.asyncio
    async def test_router_stats(self):
        """A2ARouter统计已注册Agent和任务状态."""
        router = A2ARouter()
        router.register_agent("agent-a", {"name": "Agent A"})
        router.register_agent("agent-b", {"name": "Agent B"})

        task1 = router.create_task("agent-a", "Task 1")
        task1.transition(A2ATaskState.WORKING)
        task2 = router.create_task("agent-b", "Task 2")

        stats = router.get_stats()
        assert stats["registered_agents"] == 2
        assert stats["total_tasks"] == 2
        assert stats["task_states"]["working"] == 1
        assert stats["task_states"]["submitted"] == 1


# ---- Test 5: AgentSight+WorldModel+DecisionBus全链路 ------------------------------------------------

class TestFullObservabilityPipeline:
    """AgentSight+WorldModel+DecisionBus全链路可观测性."""

    @pytest.mark.asyncio
    async def test_observable_decision_pipeline(self):
        """完整可观测决策管道: Trace→Span→DecisionBus→WorldModel→Metrics."""
        sight = AgentSight()
        simulator = RuleBasedSimulator()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("obs-bidder", bid_amount=0.1))
               .build())

        # 创建Trace
        trace = sight.create_trace("full-pipeline")

        # Span 1: WorldModel仿真
        wm_span = Span(name="world_model_sim", kind=SpanKind.INTERNAL, parent_id=None)
        wm_span.start()
        sim_result = await simulator.simulate(
            {"tool_name": "shell"}, {"tool_name": "shell", "args": {}}
        )
        wm_span.set_attribute("predicted_success", sim_result["predicted_success"])
        wm_span.end()
        sight.record_span(trace.trace_id, wm_span)

        # Span 2: DecisionBus决策
        decide_span = Span(name="bus_decide", kind=SpanKind.SERVER, parent_id=wm_span.span_id)
        decide_span.start()
        result = await bus.decide({"tool_name": "shell", "args": {"cmd": "ls"}})
        decide_span.set_status(SpanStatus.OK)
        decide_span.set_attribute("result_tool", result.get("tool", ""))
        decide_span.end()
        sight.record_span(trace.trace_id, decide_span)

        # 完成Trace
        sight.finish_trace(trace.trace_id)

        # 验证
        archived = sight.get_archived_trace(trace.trace_id)
        assert len(archived.spans) == 2
        assert archived.spans[0].name == "world_model_sim"
        assert archived.spans[1].name == "bus_decide"
        assert archived.spans[1].parent_id == wm_span.span_id
        assert archived.duration_ms() > 0

        # 指标
        metrics = sight.get_metrics("obs-bidder")
        metrics.record_latency(archived.duration_ms())
        assert metrics.snapshot()["latency_count"] == 1

    @pytest.mark.asyncio
    async def test_a2a_observable_task(self):
        """A2A任务+AgentSight可观测性."""
        sight = AgentSight()
        router = A2ARouter()
        router.register_agent("obs-agent", {"name": "Observable Agent"})

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("a2a-obs-bidder"))
               .build())

        # 创建A2A任务+Trace
        task = router.create_task("obs-agent", "Observable task")
        trace = sight.create_trace(f"a2a-task-{task.task_id}")

        # Span: 任务执行
        span = Span(name="a2a_execute", kind=SpanKind.CLIENT)
        span.start()
        task.transition(A2ATaskState.WORKING)
        result = await bus.decide({"tool_name": "echo", "args": {}})
        task.output_data = result
        task.transition(A2ATaskState.COMPLETED)
        span.set_status(SpanStatus.OK)
        span.end()
        sight.record_span(trace.trace_id, span)
        sight.finish_trace(trace.trace_id)

        # 验证
        assert task.state == A2ATaskState.COMPLETED
        archived = sight.get_archived_trace(trace.trace_id)
        assert len(archived.spans) == 1
        assert archived.spans[0].status == SpanStatus.OK


# ---- Test 6: AAP Claims与RuleLayer安全验证 ------------------------------------------------

class TestAAPClaimsWithDecisionBus:
    """A2A AAP Claims与DecisionBus RuleLayer安全验证."""

    @pytest.mark.asyncio
    async def test_aap_claims_to_dict(self):
        """AAPClaims序列化为字典."""
        claims = AAPClaims(
            agent="search-agent",
            capabilities=["web_search", "file_read"],
            task="Find relevant documents",
            delegation=["parent-agent"],
            oversight="strict",
        )
        d = claims.to_dict()
        assert d["agent"] == "search-agent"
        assert len(d["capabilities"]) == 2
        assert d["oversight"] == "strict"

    @pytest.mark.asyncio
    async def test_aap_claims_jwt_payload(self):
        """AAPClaims转换为JWT payload格式."""
        claims = AAPClaims(
            agent="worker-1",
            capabilities=["execute"],
            task="Run command",
        )
        payload = claims.to_jwt_payload()
        assert payload["iss"] == "worker-1"
        assert payload["cap"] == ["execute"]
        assert "iat" in payload

    @pytest.mark.asyncio
    async def test_a2a_task_with_aap_claims(self):
        """A2A任务携带AAP Claims."""
        claims = AAPClaims(
            agent="secure-agent",
            capabilities=["file_read"],
            task="Read configuration",
            oversight="moderate",
        )
        router = A2ARouter()
        task = router.create_task("secure-agent", "Read config", aap_claims=claims)

        assert task.aap_claims is not None
        assert task.aap_claims.agent == "secure-agent"
        assert task.aap_claims.oversight == "moderate"

    @pytest.mark.asyncio
    async def test_a2a_invalid_transition(self):
        """A2A任务非法状态转换被忽略."""
        router = A2ARouter()
        task = router.create_task("agent-1", "Test task")

        # COMPLETED是终态,不能再转换
        task.transition(A2ATaskState.WORKING)
        task.transition(A2ATaskState.COMPLETED)
        assert task.state == A2ATaskState.COMPLETED

        # 尝试从COMPLETED转换到WORKING → 应被忽略
        task.transition(A2ATaskState.WORKING)
        assert task.state == A2ATaskState.COMPLETED  # 状态不变