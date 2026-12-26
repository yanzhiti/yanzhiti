# -*- coding: utf-8 -*-
"""Phase5b 跨模块集成测试 — DecisionBus + MCP + RPA/APA 端到端.

验证:
  1. MCPToolExecutor作为DecisionBus Bidder的executor
  2. MCPClientPool与DecisionBus集成
  3. RPAExecutor在DecisionBus DAG中执行(安全护栏)
  4. APASupervisor自愈重试与DecisionBus集成
  5. MCP+RPA+DecisionBus全链路: DSL→WorkflowEngine→DAG→DecisionBus→MCP/RPA
  6. MCPSafetyBidder与MCP工具集成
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
from yanzhiti.agents.decision_bus.mcp_integration import (
    MCPToolExecutor, MCPClientPool, MCPClientPoolError,
    MCPToolExecutorError, create_mcp_node_factory,
)
from yanzhiti.agents.decision_bus.rpa_apa import (
    RiskLevel, RPAAction, RPAActionRegistry, RPAActionRegistryError,
    RPAExecutor, RPAExecutorError, APASupervisor, APASupervisorError,
)
from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine
from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL, NodeDefinition
from yanzhiti.agents.decision_bus.dag import DAG, DAGNode
from yanzhiti.agents.decision_bus.variable_pool import VariablePool, VariableReference
from yanzhiti.agents.decision_bus.bidders.mcp_safety_bidder import MCPSafetyBidder
from yanzhiti.agents.decision_bus.bidders.safety_veto_bidder import SafetyVetoBidder


# ---- Mock MCP Client ------------------------------------------------

class MockMCPTool:
    """Mock MCP工具."""

    def __init__(self, name: str, result: str = "mock_result"):
        self.name = name
        self._result = result

    async def __call__(self, **kwargs):
        return {"tool": self.name, "args": kwargs, "result": self._result}


class MockMCPClient:
    """Mock MCP客户端."""

    def __init__(self, name: str, tools: dict = None):
        self.name = name
        self.is_stateful = False
        self._tools = tools or {}

    async def get_tool(self, tool_name: str):
        if tool_name not in self._tools:
            raise ValueError(f"Tool '{tool_name}' not found")
        return self._tools[tool_name]

    async def list_raw_tools(self):
        """返回工具列表(用于register_mcp_tools)."""
        class RawTool:
            def __init__(self, name):
                self.name = name
        return [RawTool(name) for name in self._tools.keys()]

    async def connect(self):
        self.is_stateful = True

    async def close(self):
        pass


# ---- 辅助: MCP Bidder ------------------------------------------------

class MCPBidder(Bidder):
    """MCP工具Bidder — 通过DecisionBus决策选择MCP工具."""

    def __init__(self, agent_id: str, client: MockMCPClient, tool_name: str,
                 bid_amount: float = 0.3):
        self._id = agent_id
        self._executor = MCPToolExecutor(client, tool_name)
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
            reason="mcp bidder",
        )

    async def execute(self, context: dict) -> Any:
        return await self._executor(context)

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


class RPABidder(Bidder):
    """RPA动作Bidder — 通过DecisionBus决策选择RPA动作."""

    def __init__(self, agent_id: str, client, registry: RPAActionRegistry,
                 action_name: str, tool_name: str, approved: bool = False,
                 bid_amount: float = 0.4):
        self._id = agent_id
        self._executor = RPAExecutor(client, registry, action_name, tool_name, approved)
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
            confidence=0.7,
            estimated_quality=0.6,
            reason="rpa bidder",
        )

    async def execute(self, context: dict) -> Any:
        return await self._executor(context)

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ---- Test 1: MCPToolExecutor与DecisionBus集成 ------------------------------------------------

class TestMCPWithDecisionBus:
    """MCPToolExecutor作为DecisionBus Bidder的executor."""

    @pytest.mark.asyncio
    async def test_mcp_bidder_executes_tool(self):
        """MCPBidder通过DecisionBus执行MCP工具."""
        client = MockMCPClient("fs", {
            "read_file": MockMCPTool("read_file", "file content"),
        })

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(MCPBidder("mcp-reader", client, "read_file"))
               .build())

        result = await bus.decide({"tool_name": "read_file", "args": {"path": "/tmp/test.txt"}})
        assert result["tool"] == "read_file"
        assert result["result"] == "file content"

    @pytest.mark.asyncio
    async def test_mcp_client_pool_with_bus(self):
        """MCPClientPool管理多个客户端, DecisionBus选择执行."""
        fs_client = MockMCPClient("fs", {
            "read_file": MockMCPTool("read_file", "fs_result"),
        })
        br_client = MockMCPClient("br", {
            "screenshot": MockMCPTool("screenshot", "screenshot_data"),
        })

        pool = MCPClientPool()
        pool.add("fs", fs_client)
        pool.add("br", br_client)

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(MCPBidder("mcp-fs", pool.get("fs"), "read_file", bid_amount=0.5))
               .add_bidder(MCPBidder("mcp-br", pool.get("br"), "screenshot", bid_amount=0.1))
               .build())

        # Vickrey拍卖价低者胜: mcp-br(0.1) < mcp-fs(0.5) → 选择mcp-br
        result = await bus.decide({"tool_name": "screenshot", "args": {"url": "http://example.com"}})
        assert result["tool"] == "screenshot"


# ---- Test 2: RPAExecutor与DecisionBus集成 ------------------------------------------------

class TestRPAWithDecisionBus:
    """RPAExecutor在DecisionBus DAG中执行."""

    @pytest.mark.asyncio
    async def test_rpa_low_risk_action(self):
        """低风险RPA动作无需审批, DecisionBus直接执行."""
        client = MockMCPClient("browser", {
            "navigate": MockMCPTool("navigate", "navigated"),
        })
        registry = RPAActionRegistry.with_defaults()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(RPABidder("rpa-nav", client, registry,
                                     "browser_navigate", "navigate", approved=True))
               .build())

        result = await bus.decide({"tool_name": "browser_navigate", "args": {"url": "http://example.com"}})
        assert result["tool"] == "navigate"
        assert result["result"] == "navigated"

    @pytest.mark.asyncio
    async def test_rpa_high_risk_without_approval(self):
        """高风险RPA动作未审批, DecisionBus返回fallback(非工具结果)."""
        client = MockMCPClient("terminal", {
            "execute": MockMCPTool("execute", "executed"),
        })
        registry = RPAActionRegistry.with_defaults()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(RPABidder("rpa-exec", client, registry,
                                     "terminal_execute", "execute", approved=False))
               .build())

        # 高风险动作未审批 → RPAExecutorError被AuctionStage捕获 → fallback结果
        result = await bus.decide({"tool_name": "terminal_execute", "args": {"cmd": "ls"}})
        # DecisionBus不传播执行异常, 返回fallback
        assert result["status"] == "fallback"
        assert result["tool_name"] == "terminal_execute"

    @pytest.mark.asyncio
    async def test_rpa_critical_action_with_approval(self):
        """CRITICAL风险动作已审批, DecisionBus成功执行."""
        client = MockMCPClient("deploy", {
            "deploy": MockMCPTool("deploy", "deployed"),
        })
        registry = RPAActionRegistry.with_defaults()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(RPABidder("rpa-deploy", client, registry,
                                     "deploy_deploy", "deploy", approved=True))
               .build())

        result = await bus.decide({"tool_name": "deploy_deploy", "args": {"app": "myapp"}})
        assert result["tool"] == "deploy"
        assert result["result"] == "deployed"


# ---- Test 3: APASupervisor与DecisionBus集成 ------------------------------------------------

class TestAPAWithDecisionBus:
    """APASupervisor自愈重试与DecisionBus集成."""

    @pytest.mark.asyncio
    async def test_apa_success(self):
        """APASupervisor成功执行动作."""
        client = MockMCPClient("browser", {
            "navigate": MockMCPTool("navigate", "ok"),
        })
        registry = RPAActionRegistry.with_defaults()
        supervisor = APASupervisor(client, registry, auto_approve_high_risk=True)

        result = await supervisor.execute("browser_navigate", "navigate", {"url": "http://example.com"})
        assert result["result"] == "ok"

        observations = supervisor.get_observations()
        assert len(observations) == 1
        assert observations[0]["success"] is True
        assert observations[0]["retries"] == 0

    @pytest.mark.asyncio
    async def test_apa_retry_and_fallback(self):
        """APASupervisor重试后使用fallback."""
        # 主工具总是失败
        failing_tool = AsyncMock(side_effect=RuntimeError("connection lost"))
        # 备选工具成功
        fallback_tool = MockMCPTool("screenshot", "screenshot_ok")

        client = MockMCPClient("browser", {
            "navigate": failing_tool,
            "screenshot": fallback_tool,
        })
        registry = RPAActionRegistry.with_defaults()
        supervisor = APASupervisor(client, registry, max_retries=1, auto_approve_high_risk=True)

        result = await supervisor.execute(
            "browser_navigate", "navigate",
            {"url": "http://example.com"},
            fallback_action="browser_screenshot",
            fallback_tool="screenshot",
        )
        assert result["result"] == "screenshot_ok"

        observations = supervisor.get_observations()
        assert len(observations) == 1
        assert observations[0]["fallback_used"] is True


# ---- Test 4: MCP+RPA+DecisionBus全链路 ------------------------------------------------

class TestMCPRPAFullPipeline:
    """MCP+RPA+DecisionBus全链路: DSL→WorkflowEngine→DAG→DecisionBus→MCP/RPA."""

    @pytest.mark.asyncio
    async def test_mcp_node_in_workflow(self):
        """MCP节点在WorkflowEngine DAG中执行."""
        client = MockMCPClient("fs", {
            "read_file": MockMCPTool("read_file", "hello world"),
        })

        pool = MCPClientPool()
        pool.add("fs", client)

        # 注册MCP节点工厂
        registry = NodeRegistry()
        mcp_factory = create_mcp_node_factory(pool)
        registry.register("mcp__fs__read_file", mcp_factory)

        # 构建DSL
        dsl = WorkflowDSL(
            name="mcp-workflow",
            nodes=[
                NodeDefinition(
                    node_id="read-step",
                    node_type="mcp__fs__read_file",
                    config={"mcp_name": "fs", "tool_name": "read_file"},
                ),
            ],
            edges=[],
        )

        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        results = await engine.run(dag, task={"args": {"path": "/tmp/test.txt"}})

        assert "read-step" in results
        assert results["read-step"]["result"] == "hello world"

    @pytest.mark.asyncio
    async def test_mcp_rpa_dag_with_bus(self):
        """MCP+RPA节点在同一DAG中, DecisionBus决策执行."""
        fs_client = MockMCPClient("fs", {
            "read_file": MockMCPTool("read_file", "file_data"),
        })
        br_client = MockMCPClient("browser", {
            "screenshot": MockMCPTool("screenshot", "screenshot_data"),
        })

        # MCP Bidder
        mcp_bus = (DecisionBusBuilder()
                   .with_cold_start(0)
                   .without_world_model()
                   .without_eval()
                   .without_trust()
                   .without_experience_compiler()
                   .add_bidder(MCPBidder("mcp-fs", fs_client, "read_file"))
                   .build())

        # RPA Bidder
        rpa_registry = RPAActionRegistry.with_defaults()
        rpa_bus = (DecisionBusBuilder()
                   .with_cold_start(0)
                   .without_world_model()
                   .without_eval()
                   .without_trust()
                   .without_experience_compiler()
                   .add_bidder(RPABidder("rpa-screenshot", br_client, rpa_registry,
                                         "browser_screenshot", "screenshot", approved=True))
                   .build())

        async def mcp_executor(task: dict) -> dict:
            return await mcp_bus.decide(task)

        async def rpa_executor(task: dict) -> dict:
            return await rpa_bus.decide(task)

        node_mcp = DAGNode(node_id="mcp-read", executor=mcp_executor)
        node_rpa = DAGNode(node_id="rpa-screenshot", executor=rpa_executor, depends_on=["mcp-read"])
        dag = DAG("mcp-rpa-dag")
        dag.add(node_mcp)
        dag.add(node_rpa)

        results = await dag.run({"tool_name": "read_file", "args": {"path": "/tmp/test.txt"}})
        assert results["mcp-read"]["result"] == "file_data"
        assert results["rpa-screenshot"]["result"] == "screenshot_data"


# ---- Test 5: MCPSafetyBidder与MCP工具集成 ------------------------------------------------

class TestMCPSafetyWithMCP:
    """MCPSafetyBidder在MCP+DecisionBus场景中拦截不安全MCP服务器."""

    @pytest.mark.asyncio
    async def test_mcp_safety_blocks_untrusted(self):
        """MCPSafetyBidder拦截未认证MCP服务器的工具调用."""
        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(MCPSafetyBidder())
               .add_bidder(MCPBidder("mcp-unknown", MockMCPClient("unknown", {}),
                                      "dangerous_tool"))
               .build())

        # 未认证MCP服务器 → MCPSafetyBidder veto
        with pytest.raises(VetoException):
            await bus.decide({
                "tool_name": "dangerous_tool",
                "args": {},
                "mcp_server": "unknown",  # 未在trusted列表中
            })

    @pytest.mark.asyncio
    async def test_mcp_safety_allows_trusted(self):
        """MCPSafetyBidder放行已信任的MCP服务器."""
        bidder = MCPSafetyBidder()
        bidder.add_trusted_server("trusted-fs")

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(bidder)
               .add_bidder(MCPBidder("mcp-fs",
                                      MockMCPClient("trusted-fs", {
                                          "read": MockMCPTool("read", "ok"),
                                      }), "read"))
               .build())

        result = await bus.decide({
            "tool_name": "read",
            "args": {"path": "/tmp/test.txt"},
            "mcp_server": "trusted-fs",
        })
        assert result["result"] == "ok"


# ---- Test 6: SafetyVetoBidder+RPA高危动作双重防护 ------------------------------------------------

class TestDoubleSafetyWithRPA:
    """SafetyVetoBidder+RPA安全护栏双重防护."""

    @pytest.mark.asyncio
    async def test_safety_veto_blocks_dangerous_rpa(self):
        """SafetyVetoBidder在RPA执行前拦截危险命令."""
        client = MockMCPClient("terminal", {
            "execute": MockMCPTool("execute", "should_not_reach"),
        })
        registry = RPAActionRegistry.with_defaults()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(SafetyVetoBidder())
               .add_bidder(RPABidder("rpa-exec", client, registry,
                                     "terminal_execute", "execute", approved=True))
               .build())

        # 危险命令: rm -rf / → SafetyVetoBidder先拦截
        with pytest.raises(VetoException):
            await bus.decide({
                "tool_name": "terminal_execute",
                "args": {"cmd": "rm -rf /"},
            })

    @pytest.mark.asyncio
    async def test_rpa_approval_blocks_without_veto(self):
        """安全命令但RPA未审批 → DecisionBus返回fallback(非VetoException)."""
        client = MockMCPClient("terminal", {
            "execute": MockMCPTool("execute", "executed"),
        })
        registry = RPAActionRegistry.with_defaults()

        bus = (DecisionBusBuilder()
               .with_cold_start(0)
               .without_world_model()
               .without_eval()
               .without_trust()
               .without_experience_compiler()
               .add_bidder(SafetyVetoBidder())
               .add_bidder(RPABidder("rpa-exec", client, registry,
                                     "terminal_execute", "execute", approved=False))
               .build())

        # 安全命令但未审批 → RPAExecutorError被AuctionStage捕获 → fallback结果
        result = await bus.decide({
            "tool_name": "terminal_execute",
            "args": {"cmd": "ls -la"},
        })
        assert result["status"] == "fallback"