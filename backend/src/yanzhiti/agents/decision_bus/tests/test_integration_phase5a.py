# -*- coding: utf-8 -*-
"""Phase5a 跨模块集成测试 — DecisionBus + WorkflowEngine + VariablePool + NodeRegistry 端到端.

验证:
  1. DecisionBus作为DAGNode executor在WorkflowEngine DAG中运行
  2. VariablePool在DAG节点间传递DecisionBus决策结果
  3. WorkflowDSL → WorkflowEngine → DAG → DecisionBus 全链路
  4. NodeRegistry注册DecisionBus节点工厂
  5. 条件边(router)基于DecisionBus结果路由
  6. 断点续跑+VariablePool快照/回滚与DecisionBus集成
"""
from __future__ import annotations

import asyncio
import pytest

from yanzhiti.agents.decision_bus.core import (
    DecisionBus, DecisionBusBuilder, Bidder, Bid, BidderType,
    AuctionOutcome, DecisionReceipt, VetoException,
)
from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine, WorkflowEngineError
from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL, NodeDefinition, EdgeDefinition, WorkflowValidationError
from yanzhiti.agents.decision_bus.node_registry import NodeRegistry, NodeRegistryError
from yanzhiti.agents.decision_bus.variable_pool import VariablePool, VariableReference, Scope
from yanzhiti.agents.decision_bus.dag import DAG, DAGNode, FailStrategy, NodeStatus
from yanzhiti.agents.decision_bus.rule_layer import RuleLayer, VetoBidder, VetoResult
from yanzhiti.agents.decision_bus.market_layer import MarketLayer, VickreyAuction
from yanzhiti.agents.decision_bus.bidders.safety_veto_bidder import SafetyVetoBidder
from yanzhiti.agents.decision_bus.bidders.model_bidder import ModelBidder


# ---- 辅助: 简单Bidder用于测试 ------------------------------------------------

class EchoBidder(Bidder):
    """回声Bidder — 返回context中的tool_name作为结果."""

    def __init__(self, agent_id: str = "echo", bid_amount: float = 0.5):
        self._id = agent_id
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
            confidence=0.9,
            estimated_quality=0.8,
            reason="echo bidder",
        )

    async def execute(self, context: dict) -> str:
        return context.get("tool_name", "echo_result")

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


class TransformBidder(Bidder):
    """转换Bidder — 对输入做变换."""

    def __init__(self, agent_id: str = "transform", bid_amount: float = 0.3):
        self._id = agent_id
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
            reason="transform bidder",
        )

    async def execute(self, context: dict) -> dict:
        tool_name = context.get("tool_name", "unknown")
        args = context.get("args", {})
        return {"tool": tool_name, "result": f"transformed_{args.get('input', 'default')}"}

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ---- Test 1: DecisionBus作为DAG executor ------------------------------------------------

class TestDecisionBusAsDAGExecutor:
    """DecisionBus作为DAGNode的executor在DAG中运行."""

    @pytest.mark.asyncio
    async def test_single_node_dag_with_bus(self):
        """单节点DAG: DecisionBus作为executor."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        # DecisionBus.decide是async, DAGNode.executor需要是callable
        # 包装为sync callable不行, DAG.run是async, executor可以是coroutine function
        async def bus_executor(task: dict) -> str:
            return await bus.decide(task)

        node = DAGNode(node_id="decision-1", executor=bus_executor)
        dag = DAG("bus-dag")
        dag.add(node)

        results = await dag.run({"tool_name": "search", "args": {"query": "test"}})
        assert "decision-1" in results
        assert results["decision-1"] == "search"

    @pytest.mark.asyncio
    async def test_two_node_dag_with_bus(self):
        """两节点DAG: 两个DecisionBus节点串行执行."""
        bus1 = (DecisionBusBuilder()
                .without_world_model()
                .without_eval()
                .without_trust()
                .without_experience_compiler()
                .add_bidder(EchoBidder("echo-a", bid_amount=0.5))
                .build())

        bus2 = (DecisionBusBuilder()
                .without_world_model()
                .without_eval()
                .without_trust()
                .without_experience_compiler()
                .add_bidder(TransformBidder("transform-b", bid_amount=0.3))
                .build())

        async def executor_a(task: dict) -> str:
            return await bus1.decide(task)

        async def executor_b(task: dict) -> dict:
            return await bus2.decide(task)

        node_a = DAGNode(node_id="step-a", executor=executor_a)
        node_b = DAGNode(node_id="step-b", executor=executor_b, depends_on=["step-a"])
        dag = DAG("two-bus-dag")
        dag.add(node_a)
        dag.add(node_b)

        results = await dag.run({"tool_name": "search", "args": {"input": "hello"}})
        assert results["step-a"] == "search"
        assert results["step-b"]["tool"] == "search"
        assert results["step-b"]["result"] == "transformed_hello"


# ---- Test 2: VariablePool传递DecisionBus结果 ------------------------------------------------

class TestVariablePoolWithDecisionBus:
    """VariablePool在DecisionBus决策间传递结果."""

    @pytest.mark.asyncio
    async def test_pool_stores_bus_results(self):
        """DecisionBus结果存入VariablePool, 后续节点通过引用解析."""
        pool = VariablePool()
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        # 第一步: DecisionBus决策
        result = await bus.decide({"tool_name": "search", "args": {}})
        pool.set_node_result("search_node", result)

        # 第二步: 通过VariablePool获取节点结果(单段路径用get_node_result)
        resolved = pool.get_node_result("search_node")
        assert resolved == "search"

    @pytest.mark.asyncio
    async def test_pool_resolve_nested_bus_result(self):
        """DecisionBus返回dict结果, VariablePool解析嵌套路径."""
        pool = VariablePool()
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(TransformBidder("transform-1"))
               .build())

        result = await bus.decide({"tool_name": "analyze", "args": {"input": "data"}})
        pool.set_node_result("analyze_node", result)

        # 解析嵌套路径
        ref = VariableReference("{{analyze_node.result}}")
        resolved = pool.resolve(ref)
        assert resolved == "transformed_data"

    @pytest.mark.asyncio
    async def test_pool_snapshot_rollback_with_bus(self):
        """VariablePool快照/回滚与DecisionBus集成."""
        pool = VariablePool()
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        # 第一次决策
        result1 = await bus.decide({"tool_name": "search", "args": {}})
        pool.set_node_result("node-1", result1)
        snap_id = pool.snapshot()

        # 第二次决策覆盖
        result2 = await bus.decide({"tool_name": "analyze", "args": {}})
        pool.set_node_result("node-1", result2)
        assert pool.get_node_result("node-1") == "analyze"

        # 回滚
        pool.rollback(snap_id)
        assert pool.get_node_result("node-1") == "search"


# ---- Test 3: WorkflowEngine + DecisionBus全链路 ------------------------------------------------

class TestWorkflowEngineWithDecisionBus:
    """WorkflowEngine构建DAG, DecisionBus作为节点执行器."""

    @pytest.mark.asyncio
    async def test_engine_with_bus_node_factory(self):
        """NodeRegistry注册DecisionBus节点工厂, WorkflowEngine构建DAG."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-factory"))
               .build())

        # 注册DecisionBus节点工厂
        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        # 构建DSL
        dsl = WorkflowDSL(
            name="bus-workflow",
            nodes=[
                NodeDefinition(node_id="step-1", node_type="decision",
                               config={"tool_name": "search"}),
                NodeDefinition(node_id="step-2", node_type="decision",
                               config={"tool_name": "analyze"},
                               depends_on=["step-1"]),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)

        results = await engine.run(dag, task={"args": {"query": "test"}})
        assert "step-1" in results
        assert "step-2" in results
        # EchoBidder returns tool_name from context
        assert results["step-1"] == "search"
        assert results["step-2"] == "analyze"

    @pytest.mark.asyncio
    async def test_engine_pool_has_results(self):
        """WorkflowEngine执行后VariablePool包含所有节点结果."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(TransformBidder("transform-1"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="pool-workflow",
            nodes=[
                NodeDefinition(node_id="node-a", node_type="decision",
                               config={"tool_name": "extract"}),
                NodeDefinition(node_id="node-b", node_type="decision",
                               config={"tool_name": "summarize"},
                               depends_on=["node-a"]),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        await engine.run(dag, task={"args": {"input": "data"}})

        # 验证VariablePool中有结果
        pool = engine.variable_pool
        result_a = pool.get_node_result("node-a")
        assert result_a["tool"] == "extract"
        result_b = pool.get_node_result("node-b")
        assert result_b["tool"] == "summarize"


def _make_bus_executor(bus: DecisionBus, config: dict):
    """创建DecisionBus执行器工厂函数."""
    tool_name = config.get("tool_name", "default")

    async def executor(task: dict) -> str:
        ctx = {"tool_name": tool_name, "args": task.get("args", {})}
        return await bus.decide(ctx)

    return executor


# ---- Test 4: NodeRegistry自定义DecisionBus工厂 ------------------------------------------------

class TestNodeRegistryWithDecisionBus:
    """NodeRegistry注册多种DecisionBus工厂."""

    def test_register_decision_bus_factory(self):
        """注册decision类型工厂."""
        registry = NodeRegistry()
        registry.register("decision", lambda config: lambda task: "ok")
        executor = registry.create_executor("decision", {"model": "gpt-4"})
        assert callable(executor)

    def test_register_multiple_bus_factories(self):
        """注册多种DecisionBus工厂(不同bidder配置)."""
        registry = NodeRegistry()

        # 安全决策工厂
        registry.register("safe-decision", lambda config: lambda task: "safe_result")
        # 快速决策工厂
        registry.register("fast-decision", lambda config: lambda task: "fast_result")

        safe_exec = registry.create_executor("safe-decision", {})
        fast_exec = registry.create_executor("fast-decision", {})
        assert safe_exec({}) == "safe_result"
        assert fast_exec({}) == "fast_result"

    def test_unregistered_type_raises(self):
        """未注册类型抛出NodeRegistryError."""
        registry = NodeRegistry()
        with pytest.raises(NodeRegistryError):
            registry.create_executor("unknown-type", {})

    @pytest.mark.asyncio
    async def test_with_defaults_plus_custom(self):
        """默认工厂+自定义DecisionBus工厂共存."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-custom"))
               .build())

        registry = NodeRegistry.with_defaults()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        # 默认工厂仍可用
        tool_exec = registry.create_executor("tool", {"tool": "web_search"})
        assert callable(tool_exec)

        # 自定义DecisionBus工厂也可用
        decision_exec = registry.create_executor("decision", {"tool_name": "search"})
        result = await decision_exec({"args": {}})
        assert result == "search"


# ---- Test 5: 条件边router基于DecisionBus结果路由 ------------------------------------------------

class TestRouterWithDecisionBus:
    """条件边router基于DecisionBus决策结果路由到不同节点."""

    @pytest.mark.asyncio
    async def test_router_routes_by_bus_result(self):
        """DecisionBus结果决定DAG路由方向."""
        bus_high = (DecisionBusBuilder()
                    .without_world_model()
                    .without_eval()
                    .without_trust()
                    .without_experience_compiler()
                    .add_bidder(EchoBidder("high-bidder", bid_amount=0.1))
                    .build())

        bus_low = (DecisionBusBuilder()
                   .without_world_model()
                   .without_eval()
                   .without_trust()
                   .without_experience_compiler()
                   .add_bidder(EchoBidder("low-bidder", bid_amount=0.9))
                   .build())

        # Router: 如果结果包含"search"则走path-a, 否则走path-b
        def search_router(result):
            if "search" in str(result).lower():
                return "path-a"
            return "path-b"

        async def exec_decision(task: dict) -> str:
            return await bus_high.decide(task)

        async def exec_path_a(task: dict) -> str:
            return "path-a-result"

        async def exec_path_b(task: dict) -> str:
            return "path-b-result"

        node_decision = DAGNode(
            node_id="decision",
            executor=exec_decision,
            router=search_router,
        )
        node_a = DAGNode(node_id="path-a", executor=exec_path_a)
        node_b = DAGNode(node_id="path-b", executor=exec_path_b)

        dag = DAG("router-dag")
        dag.add(node_decision)
        dag.add(node_a)
        dag.add(node_b)

        # DecisionBus返回"search" → router走path-a
        results = await dag.run({"tool_name": "search", "args": {}})
        assert results["decision"] == "search"
        assert results.get("path-a") == "path-a-result"

    @pytest.mark.asyncio
    async def test_router_default_path(self):
        """Router返回不匹配任何节点时, DAG正常完成(无路由)."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        async def exec_decision(task: dict) -> str:
            return await bus.decide(task)

        def always_unknown_router(result):
            return "nonexistent-path"

        node = DAGNode(
            node_id="decision",
            executor=exec_decision,
            router=always_unknown_router,
        )
        dag = DAG("no-route-dag")
        dag.add(node)
        results = await dag.run({"tool_name": "search", "args": {}})
        assert results["decision"] == "search"


# ---- Test 6: VetoBidder在WorkflowEngine中拦截 ------------------------------------------------

class TestVetoInWorkflowEngine:
    """SafetyVetoBidder在WorkflowEngine DAG中拦截危险节点."""

    @pytest.mark.asyncio
    async def test_veto_blocks_dangerous_node(self):
        """SafetyVetoBidder拦截危险工具, DAG节点抛出VetoException."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(SafetyVetoBidder())
               .add_bidder(EchoBidder("echo-1"))
               .build())

        async def exec_decision(task: dict) -> str:
            return await bus.decide(task)

        # 危险工具: rm -rf / (完整命令在args中, 匹配SafetyVetoBidder的rm\s+-rf\s+/模式)
        node = DAGNode(node_id="dangerous", executor=exec_decision)
        dag = DAG("veto-dag")
        dag.add(node)

        # DAG将VetoException包装为RuntimeError
        with pytest.raises(RuntimeError, match="safety_veto"):
            await dag.run({"tool_name": "shell", "args": {"command": "rm -rf /"}})

    @pytest.mark.asyncio
    async def test_veto_allows_safe_node(self):
        """SafetyVetoBidder放行安全工具."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(SafetyVetoBidder())
               .add_bidder(EchoBidder("echo-1"))
               .build())

        async def exec_decision(task: dict) -> str:
            return await bus.decide(task)

        node = DAGNode(node_id="safe", executor=exec_decision)
        dag = DAG("safe-dag")
        dag.add(node)

        results = await dag.run({"tool_name": "search", "args": {"query": "test"}})
        assert results["safe"] == "search"


# ---- Test 7: DecisionBusBuilder + WorkflowEngine集成 ------------------------------------------------

class TestBusBuilderWithWorkflowEngine:
    """DecisionBusBuilder配置不同策略, 与WorkflowEngine集成."""

    @pytest.mark.asyncio
    async def test_builder_cold_start_with_engine(self):
        """冷启动模式: 前N次决策跳过拍卖."""
        bus = (DecisionBusBuilder()
               .with_cold_start(3)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="cold-start-workflow",
            nodes=[
                NodeDefinition(node_id="n1", node_type="decision",
                               config={"tool_name": "search"}),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)

        # 冷启动阶段: 跳过拍卖, 直接fallback
        results = await engine.run(dag, task={"args": {}})
        assert "n1" in results

    @pytest.mark.asyncio
    async def test_builder_with_safety_and_model(self):
        """Builder配置SafetyVetoBidder + ModelBidder."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(SafetyVetoBidder())
               .add_bidder(ModelBidder("gpt-4"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="safe-model-workflow",
            nodes=[
                NodeDefinition(node_id="safe-step", node_type="decision",
                               config={"tool_name": "search"}),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        results = await engine.run(dag, task={"args": {"query": "test"}})
        assert "safe-step" in results


# ---- Test 8: VariablePool引用解析在WorkflowEngine中 ------------------------------------------------

class TestVariablePoolResolutionInWorkflow:
    """VariablePool {{node_id.field}}引用在WorkflowEngine DAG中自动解析."""

    @pytest.mark.asyncio
    async def test_pool_resolve_after_engine_run(self):
        """WorkflowEngine执行后, VariablePool可解析节点结果引用."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(TransformBidder("transform-1"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="resolve-workflow",
            nodes=[
                NodeDefinition(node_id="extract", node_type="decision",
                               config={"tool_name": "extract"}),
                NodeDefinition(node_id="summarize", node_type="decision",
                               config={"tool_name": "summarize"},
                               depends_on=["extract"]),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        await engine.run(dag, task={"args": {"input": "data"}})

        pool = engine.variable_pool
        # 解析节点结果
        ref = VariableReference("{{extract.result}}")
        resolved = pool.resolve(ref)
        assert resolved == "transformed_data"

    @pytest.mark.asyncio
    async def test_pool_global_vars_with_bus(self):
        """全局变量与DecisionBus结果共存."""
        pool = VariablePool()
        pool.set("model", "gpt-4")
        pool.set("temperature", 0.7)

        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        result = await bus.decide({"tool_name": "search", "args": {}})
        pool.set_node_result("search", result)

        # 全局变量和节点结果都可以解析
        assert pool.get("model") == "gpt-4"
        assert pool.get_node_result("search") == "search"

    @pytest.mark.asyncio
    async def test_pool_string_template_resolution(self):
        """VariablePool.resolve_string解析模板中的DecisionBus结果引用."""
        pool = VariablePool()
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(TransformBidder("transform-1"))
               .build())

        result = await bus.decide({"tool_name": "extract", "args": {"input": "data"}})
        pool.set_node_result("extract", result)
        pool.set("prefix", "Result:")

        # 模板解析
        template = "{{prefix}} {{extract.result}}"
        resolved = pool.resolve_string(template)
        assert resolved == "Result: transformed_data"


# ---- Test 9: 多DecisionBus实例在DAG中协作 ------------------------------------------------

class TestMultipleBusInstancesInDAG:
    """多个DecisionBus实例(不同配置)在同一DAG中协作."""

    @pytest.mark.asyncio
    async def test_two_bus_different_config(self):
        """安全Bus+快速Bus在同一DAG中协作."""
        # 安全Bus: 有SafetyVetoBidder
        safe_bus = (DecisionBusBuilder()
                    .without_world_model()
                    .without_eval()
                    .without_trust()
                    .without_experience_compiler()
                    .add_bidder(SafetyVetoBidder())
                    .add_bidder(EchoBidder("safe-echo", bid_amount=0.3))
                    .build())

        # 快速Bus: 无SafetyVetoBidder, 更便宜
        fast_bus = (DecisionBusBuilder()
                    .without_world_model()
                    .without_eval()
                    .without_trust()
                    .without_experience_compiler()
                    .add_bidder(EchoBidder("fast-echo", bid_amount=0.1))
                    .build())

        async def safe_executor(task: dict) -> str:
            return await safe_bus.decide(task)

        async def fast_executor(task: dict) -> str:
            return await fast_bus.decide(task)

        node_safe = DAGNode(node_id="safe-step", executor=safe_executor)
        node_fast = DAGNode(node_id="fast-step", executor=fast_executor, depends_on=["safe-step"])
        dag = DAG("multi-bus-dag")
        dag.add(node_safe)
        dag.add(node_fast)

        results = await dag.run({"tool_name": "search", "args": {}})
        assert results["safe-step"] == "search"
        assert results["fast-step"] == "search"

    @pytest.mark.asyncio
    async def test_safe_bus_veto_propagates(self):
        """安全Bus拦截, 快速Bus不执行(依赖节点被跳过)."""
        safe_bus = (DecisionBusBuilder()
                    .without_world_model()
                    .without_eval()
                    .without_trust()
                    .without_experience_compiler()
                    .add_bidder(SafetyVetoBidder())
                    .add_bidder(EchoBidder("safe-echo"))
                    .build())

        fast_bus = (DecisionBusBuilder()
                    .without_world_model()
                    .without_eval()
                    .without_trust()
                    .without_experience_compiler()
                    .add_bidder(EchoBidder("fast-echo"))
                    .build())

        async def safe_executor(task: dict) -> str:
            return await safe_bus.decide(task)

        async def fast_executor(task: dict) -> str:
            return await fast_bus.decide(task)

        node_safe = DAGNode(node_id="dangerous-step", executor=safe_executor, critical=True)
        node_fast = DAGNode(node_id="fast-step", executor=fast_executor, depends_on=["dangerous-step"])
        dag = DAG("veto-propagate-dag")
        dag.add(node_safe)
        dag.add(node_fast)

        # VetoException应该抛出
        # DAG将VetoException包装为RuntimeError
        with pytest.raises(RuntimeError, match="safety_veto"):
            await dag.run({"tool_name": "shell", "args": {"command": "rm -rf /"}})


# ---- Test 10: DecisionBus统计与WorkflowEngine集成 ------------------------------------------------

class TestBusStatsWithWorkflowEngine:
    """DecisionBus统计信息在WorkflowEngine执行后更新."""

    @pytest.mark.asyncio
    async def test_stats_after_workflow_run(self):
        """WorkflowEngine执行后, DecisionBus统计正确."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="stats-workflow",
            nodes=[
                NodeDefinition(node_id="n1", node_type="decision",
                               config={"tool_name": "search"}),
                NodeDefinition(node_id="n2", node_type="decision",
                               config={"tool_name": "analyze"},
                               depends_on=["n1"]),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        await engine.run(dag, task={"args": {}})

        stats = bus.get_stats()
        assert stats["total_decisions"] == 2
        assert stats["market_bidders"] == 1

    @pytest.mark.asyncio
    async def test_multiple_runs_accumulate_stats(self):
        """多次WorkflowEngine执行, 统计累加."""
        bus = (DecisionBusBuilder()
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(EchoBidder("echo-1"))
               .build())

        registry = NodeRegistry()
        registry.register("decision", lambda config: _make_bus_executor(bus, config))

        dsl = WorkflowDSL(
            name="accum-workflow",
            nodes=[
                NodeDefinition(node_id="n1", node_type="decision",
                               config={"tool_name": "search"}),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)

        # 执行3次, 每次重建DAG(因为DAG有内部状态)
        for _ in range(3):
            dag = engine.build_dag(dsl)
            await engine.run(dag, task={"args": {}})

        stats = bus.get_stats()
        assert stats["total_decisions"] == 3