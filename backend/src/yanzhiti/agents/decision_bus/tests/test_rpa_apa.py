# -*- coding: utf-8 -*-
"""P1b RPA→APA 跃迁 TDD 测试。

测试覆盖：
  1. RPAExecutor —— RPA 动作执行体（浏览器/终端/文件/部署）
  2. RPAActionRegistry —— RPA 动作注册表（安全元数据+审批流）
  3. APASupervisor —— APA 适配器（自愈+感知+自适应路由）
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---- 测试目标（尚未实现，Red 阶段应全部 FAIL）---------------------------

from yanzhiti.agents.decision_bus.rpa_apa import (
    APASupervisor,
    APASupervisorError,
    RPAAction,
    RPAActionRegistry,
    RPAActionRegistryError,
    RPAExecutor,
    RPAExecutorError,
    RiskLevel,
)


# =========================================================================
# 1. RiskLevel 测试
# =========================================================================
class TestRiskLevel:
    """风险等级枚举测试。"""

    def test_risk_levels_exist(self):
        """风险等级 LOW/MEDIUM/HIGH/CRITICAL 都存在。"""
        assert RiskLevel.LOW is not None
        assert RiskLevel.MEDIUM is not None
        assert RiskLevel.HIGH is not None
        assert RiskLevel.CRITICAL is not None

    def test_risk_level_ordering(self):
        """风险等级可比较大小。"""
        assert RiskLevel.LOW < RiskLevel.MEDIUM
        assert RiskLevel.MEDIUM < RiskLevel.HIGH
        assert RiskLevel.HIGH < RiskLevel.CRITICAL


# =========================================================================
# 2. RPAAction 测试
# =========================================================================
class TestRPAAction:
    """RPA 动作定义测试。"""

    def test_create_action(self):
        """创建 RPA 动作定义。"""
        action = RPAAction(
            name="browser_navigate",
            category="browser",
            risk_level=RiskLevel.LOW,
            description="Navigate to a URL",
            parameters={"url": {"type": "string", "required": True}},
        )
        assert action.name == "browser_navigate"
        assert action.category == "browser"
        assert action.risk_level == RiskLevel.LOW

    def test_action_requires_approval_high_risk(self):
        """HIGH 及以上风险等级的动作需要审批。"""
        action_high = RPAAction(
            name="terminal_execute",
            category="terminal",
            risk_level=RiskLevel.HIGH,
            description="Execute terminal command",
        )
        assert action_high.needs_approval is True

    def test_action_no_approval_low_risk(self):
        """LOW 风险等级的动作不需要审批。"""
        action_low = RPAAction(
            name="browser_navigate",
            category="browser",
            risk_level=RiskLevel.LOW,
            description="Navigate to a URL",
        )
        assert action_low.needs_approval is False

    def test_action_requires_approval_override(self):
        """可手动覆盖审批要求。"""
        action = RPAAction(
            name="safe_terminal",
            category="terminal",
            risk_level=RiskLevel.HIGH,
            description="Safe terminal",
            requires_approval=False,
        )
        assert action.requires_approval is False

    def test_action_from_dict(self):
        """从字典创建 RPAAction。"""
        action = RPAAction.from_dict({
            "name": "browser_click",
            "category": "browser",
            "risk_level": "low",
            "description": "Click an element",
        })
        assert action.name == "browser_click"
        assert action.risk_level == RiskLevel.LOW


# =========================================================================
# 3. RPAActionRegistry 测试
# =========================================================================
class TestRPAActionRegistry:
    """RPA 动作注册表测试。"""

    def test_register_and_get_action(self):
        """注册并获取动作。"""
        registry = RPAActionRegistry()
        action = RPAAction(
            name="browser_navigate",
            category="browser",
            risk_level=RiskLevel.LOW,
            description="Navigate to a URL",
        )
        registry.register(action)
        assert registry.get("browser_navigate") is action

    def test_get_missing_action_raises(self):
        """获取不存在的动作应抛出 RPAActionRegistryError。"""
        registry = RPAActionRegistry()
        with pytest.raises(RPAActionRegistryError, match="not found"):
            registry.get("nonexistent")

    def test_unregister_action(self):
        """取消注册动作。"""
        registry = RPAActionRegistry()
        action = RPAAction(
            name="browser_click",
            category="browser",
            risk_level=RiskLevel.LOW,
            description="Click",
        )
        registry.register(action)
        registry.unregister("browser_click")
        with pytest.raises(RPAActionRegistryError):
            registry.get("browser_click")

    def test_list_by_category(self):
        """按类别列出动作。"""
        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))
        registry.register(RPAAction("click", "browser", RiskLevel.LOW, "Click"))
        registry.register(RPAAction("exec", "terminal", RiskLevel.HIGH, "Execute"))

        browser_actions = registry.list_by_category("browser")
        assert len(browser_actions) == 2
        terminal_actions = registry.list_by_category("terminal")
        assert len(terminal_actions) == 1

    def test_list_by_risk_level(self):
        """按风险等级列出动作。"""
        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))
        registry.register(RPAAction("exec", "terminal", RiskLevel.HIGH, "Execute"))

        high_risk = registry.list_by_risk_level(RiskLevel.HIGH)
        assert len(high_risk) == 1
        assert high_risk[0].name == "exec"

    def test_list_all(self):
        """列出所有已注册动作。"""
        registry = RPAActionRegistry()
        registry.register(RPAAction("a", "browser", RiskLevel.LOW, "A"))
        registry.register(RPAAction("b", "terminal", RiskLevel.HIGH, "B"))
        assert len(registry.list_all()) == 2

    def test_with_defaults(self):
        """with_defaults 注册默认 RPA 动作集。"""
        registry = RPAActionRegistry.with_defaults()
        # 应包含 browser/terminal/file 类别
        assert len(registry.list_by_category("browser")) > 0
        assert len(registry.list_by_category("terminal")) > 0

    def test_check_approval_required(self):
        """检查动作是否需要审批。"""
        registry = RPAActionRegistry()
        registry.register(RPAAction("safe", "browser", RiskLevel.LOW, "Safe"))
        registry.register(RPAAction("danger", "terminal", RiskLevel.HIGH, "Danger"))

        assert registry.check_approval_required("safe") is False
        assert registry.check_approval_required("danger") is True


# =========================================================================
# 4. RPAExecutor 测试
# =========================================================================
class TestRPAExecutor:
    """RPA 动作执行体测试。"""

    @pytest.mark.asyncio
    async def test_execute_with_mcp_tool(self):
        """通过 MCP 工具执行 RPA 动作。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value={"status": "ok", "url": "https://example.com"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("browser_navigate", "browser", RiskLevel.LOW, "Navigate"))

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="browser_navigate",
            tool_name="navigate",
        )
        result = await executor({"url": "https://example.com"})

        mock_tool.assert_awaited_once_with(url="https://example.com")
        assert result["status"] == "ok"

    @pytest.mark.asyncio
    async def test_execute_high_risk_without_approval_raises(self):
        """高风险动作未审批应抛出 RPAExecutorError。"""
        mock_client = MagicMock()
        registry = RPAActionRegistry()
        registry.register(RPAAction("terminal_exec", "terminal", RiskLevel.HIGH, "Execute"))

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="terminal_exec",
            tool_name="execute",
        )
        with pytest.raises(RPAExecutorError, match="approval"):
            await executor({"command": "rm -rf /"})

    @pytest.mark.asyncio
    async def test_execute_high_risk_with_approval(self):
        """高风险动作通过审批后可执行。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value={"exit_code": 0})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("terminal_exec", "terminal", RiskLevel.HIGH, "Execute"))

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="terminal_exec",
            tool_name="execute",
            approved=True,
        )
        result = await executor({"command": "ls -la"})
        assert result["exit_code"] == 0

    @pytest.mark.asyncio
    async def test_execute_unknown_action_raises(self):
        """执行未注册的动作应抛出 RPAExecutorError。"""
        mock_client = MagicMock()
        registry = RPAActionRegistry()

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="unknown_action",
            tool_name="unknown",
        )
        with pytest.raises(RPAExecutorError, match="not registered"):
            await executor({})

    @pytest.mark.asyncio
    async def test_execute_mcp_error_wrapped(self):
        """MCP 工具调用异常应包装为 RPAExecutorError。"""
        mock_client = MagicMock()
        mock_client.get_tool = AsyncMock(side_effect=ConnectionError("MCP down"))

        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="nav",
            tool_name="navigate",
        )
        with pytest.raises(RPAExecutorError, match="MCP down"):
            await executor({"url": "https://example.com"})

    def test_executor_repr(self):
        """执行体有可读的 repr。"""
        mock_client = MagicMock()
        mock_client.name = "browser"
        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))

        executor = RPAExecutor(
            mcp_client=mock_client,
            action_registry=registry,
            action_name="nav",
            tool_name="navigate",
        )
        assert "nav" in repr(executor)
        assert "browser" in repr(executor)


# =========================================================================
# 5. APASupervisor 测试
# =========================================================================
class TestAPASupervisor:
    """APA 适配器测试 —— 自愈+感知+自适应路由。"""

    @pytest.mark.asyncio
    async def test_supervisor_retries_on_failure(self):
        """动作失败时 APA 监督器自动重试。"""
        mock_client = MagicMock()
        # 第一次失败，第二次成功
        mock_tool = AsyncMock(side_effect=[RuntimeError("timeout"), {"status": "ok"}])
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
            max_retries=3,
        )
        result = await supervisor.execute(
            action_name="nav",
            tool_name="navigate",
            task={"url": "https://example.com"},
        )
        assert result["status"] == "ok"
        assert mock_tool.call_count == 2  # 第一次失败 + 重试成功

    @pytest.mark.asyncio
    async def test_supervisor_exhausts_retries(self):
        """重试次数耗尽后抛出 APASupervisorError。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(side_effect=RuntimeError("always fails"))
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
            max_retries=2,
        )
        with pytest.raises(APASupervisorError, match="always fails"):
            await supervisor.execute(
                action_name="nav",
                tool_name="navigate",
                task={"url": "https://example.com"},
            )

    @pytest.mark.asyncio
    async def test_supervisor_fallback_action(self):
        """失败后使用备选动作（APA 自适应路由）。"""
        mock_client = MagicMock()
        # 主动作失败
        primary_tool = AsyncMock(side_effect=RuntimeError("primary failed"))
        # 备选动作成功
        fallback_tool = AsyncMock(return_value={"status": "ok", "via": "fallback"})

        # get_tool 根据 tool_name 返回不同 mock
        async def mock_get_tool(name):
            if name == "navigate":
                return primary_tool
            elif name == "navigate_v2":
                return fallback_tool
            raise ValueError(f"Unknown tool: {name}")

        mock_client.get_tool = AsyncMock(side_effect=mock_get_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))
        registry.register(RPAAction("nav_v2", "browser", RiskLevel.LOW, "Navigate V2"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
            max_retries=1,
        )
        result = await supervisor.execute(
            action_name="nav",
            tool_name="navigate",
            task={"url": "https://example.com"},
            fallback_action="nav_v2",
            fallback_tool="navigate_v2",
        )
        assert result["via"] == "fallback"

    @pytest.mark.asyncio
    async def test_supervisor_observes_result(self):
        """APA 监督器可观察执行结果并记录感知信息。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value={"status": "ok", "data": "result"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("nav", "browser", RiskLevel.LOW, "Navigate"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
        )
        result = await supervisor.execute(
            action_name="nav",
            tool_name="navigate",
            task={"url": "https://example.com"},
        )

        # 感知记录应包含执行信息
        observations = supervisor.get_observations()
        assert len(observations) > 0
        obs = observations[-1]
        assert obs["action"] == "nav"
        assert obs["success"] is True

    @pytest.mark.asyncio
    async def test_supervisor_high_risk_auto_approval_disabled(self):
        """APA 监督器默认不对高风险动作自动审批。"""
        mock_client = MagicMock()
        registry = RPAActionRegistry()
        registry.register(RPAAction("exec", "terminal", RiskLevel.HIGH, "Execute"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
            auto_approve_high_risk=False,
        )
        with pytest.raises(RPAExecutorError, match="approval"):
            await supervisor.execute(
                action_name="exec",
                tool_name="execute",
                task={"command": "rm -rf /"},
            )

    @pytest.mark.asyncio
    async def test_supervisor_high_risk_auto_approval_enabled(self):
        """APA 监督器开启自动审批后可执行高风险动作。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value={"exit_code": 0})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        registry = RPAActionRegistry()
        registry.register(RPAAction("exec", "terminal", RiskLevel.HIGH, "Execute"))

        supervisor = APASupervisor(
            mcp_client=mock_client,
            action_registry=registry,
            auto_approve_high_risk=True,
        )
        result = await supervisor.execute(
            action_name="exec",
            tool_name="execute",
            task={"command": "ls"},
        )
        assert result["exit_code"] == 0