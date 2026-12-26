# -*- coding: utf-8 -*-
"""P1a MCP-Workflow 集成 TDD 测试。

测试覆盖：
  1. MCPToolExecutor —— MCP 工具调用执行体
  2. MCPClientPool —— MCP 客户端池管理
  3. MCPNodeFactory —— MCP 节点工厂（注册到 NodeRegistry）
  4. MCPWorkflowIntegration —— 端到端工作流调用 MCP 工具
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ---- 测试目标（尚未实现，Red 阶段应全部 FAIL）---------------------------

from yanzhiti.agents.decision_bus.mcp_integration import (
    MCPClientPool,
    MCPClientPoolError,
    MCPToolExecutor,
    MCPToolExecutorError,
    create_mcp_node_factory,
    register_mcp_tools,
)


# =========================================================================
# 1. MCPToolExecutor 测试
# =========================================================================
class TestMCPToolExecutor:
    """MCP 工具调用执行体测试。"""

    @pytest.mark.asyncio
    async def test_call_tool_with_args(self):
        """调用 MCP 工具，传入 args 参数。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value={"content": "file content"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        executor = MCPToolExecutor(mock_client, "read_file")
        result = await executor({"args": {"path": "/tmp/test.txt"}})

        mock_client.get_tool.assert_awaited_once_with("read_file")
        mock_tool.assert_awaited_once_with(path="/tmp/test.txt")
        assert result == {"content": "file content"}

    @pytest.mark.asyncio
    async def test_call_tool_with_flat_task(self):
        """调用 MCP 工具，task 直接是参数字典（无 args 键）。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(return_value="ok")
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        executor = MCPToolExecutor(mock_client, "write_file")
        result = await executor({"path": "/tmp/out.txt", "content": "hello"})

        mock_tool.assert_awaited_once_with(path="/tmp/out.txt", content="hello")
        assert result == "ok"

    @pytest.mark.asyncio
    async def test_call_tool_error_wrapped(self):
        """MCP 工具调用异常应包装为 MCPToolExecutorError。"""
        mock_client = MagicMock()
        mock_client.get_tool = AsyncMock(side_effect=ValueError("tool not found"))

        executor = MCPToolExecutor(mock_client, "missing_tool")
        with pytest.raises(MCPToolExecutorError, match="missing_tool"):
            await executor({"args": {}})

    @pytest.mark.asyncio
    async def test_tool_execution_error_wrapped(self):
        """工具执行异常应包装为 MCPToolExecutorError。"""
        mock_client = MagicMock()
        mock_tool = AsyncMock(side_effect=RuntimeError("execution failed"))
        mock_client.get_tool = AsyncMock(return_value=mock_tool)

        executor = MCPToolExecutor(mock_client, "bad_tool")
        with pytest.raises(MCPToolExecutorError, match="execution failed"):
            await executor({"args": {}})

    def test_executor_repr(self):
        """执行体有可读的 repr。"""
        mock_client = MagicMock()
        mock_client.name = "filesystem"
        executor = MCPToolExecutor(mock_client, "read_file")
        assert "filesystem" in repr(executor)
        assert "read_file" in repr(executor)


# =========================================================================
# 2. MCPClientPool 测试
# =========================================================================
class TestMCPClientPool:
    """MCP 客户端池管理测试。"""

    def test_add_and_get_client(self):
        """添加并获取 MCP 客户端。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "filesystem"

        pool.add("filesystem", mock_client)
        assert pool.get("filesystem") is mock_client

    def test_get_missing_client_raises(self):
        """获取不存在的客户端应抛出 MCPClientPoolError。"""
        pool = MCPClientPool()
        with pytest.raises(MCPClientPoolError, match="not found"):
            pool.get("nonexistent")

    def test_add_duplicate_overwrites(self):
        """重复添加同名客户端应覆盖。"""
        pool = MCPClientPool()
        client1 = MagicMock()
        client2 = MagicMock()

        pool.add("fs", client1)
        pool.add("fs", client2)
        assert pool.get("fs") is client2

    def test_remove_client(self):
        """移除 MCP 客户端。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        pool.add("fs", mock_client)

        pool.remove("fs")
        with pytest.raises(MCPClientPoolError):
            pool.get("fs")

    def test_remove_missing_raises(self):
        """移除不存在的客户端应抛出 MCPClientPoolError。"""
        pool = MCPClientPool()
        with pytest.raises(MCPClientPoolError, match="not found"):
            pool.remove("nonexistent")

    def test_list_clients(self):
        """列出所有已注册的客户端名称。"""
        pool = MCPClientPool()
        pool.add("fs", MagicMock())
        pool.add("browser", MagicMock())

        names = pool.list_clients()
        assert set(names) == {"fs", "browser"}

    def test_has_client(self):
        """检查客户端是否存在。"""
        pool = MCPClientPool()
        pool.add("fs", MagicMock())

        assert pool.has_client("fs") is True
        assert pool.has_client("nonexistent") is False

    @pytest.mark.asyncio
    async def test_connect_all_stateful(self):
        """connect_all 仅连接有状态客户端。"""
        pool = MCPClientPool()
        stateful = MagicMock()
        stateful.is_stateful = True
        stateful.connect = AsyncMock()
        stateless = MagicMock()
        stateless.is_stateful = False

        pool.add("sf", stateful)
        pool.add("sl", stateless)
        await pool.connect_all()

        stateful.connect.assert_awaited_once()
        stateless.connect.assert_not_called()

    @pytest.mark.asyncio
    async def test_close_all_stateful(self):
        """close_all 仅关闭有状态客户端。"""
        pool = MCPClientPool()
        stateful = MagicMock()
        stateful.is_stateful = True
        stateful.close = AsyncMock()
        stateless = MagicMock()
        stateless.is_stateful = False

        pool.add("sf", stateful)
        pool.add("sl", stateless)
        await pool.close_all()

        stateful.close.assert_awaited_once()
        stateless.close.assert_not_called()


# =========================================================================
# 3. MCPNodeFactory 测试
# =========================================================================
class TestMCPNodeFactory:
    """MCP 节点工厂测试。"""

    def test_create_factory_returns_callable(self):
        """create_mcp_node_factory 返回可调用工厂。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        pool.add("fs", mock_client)

        factory = create_mcp_node_factory(pool)
        assert callable(factory)

    @pytest.mark.asyncio
    async def test_factory_creates_executor(self):
        """工厂根据 config 创建 MCPToolExecutor。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"
        pool.add("fs", mock_client)

        factory = create_mcp_node_factory(pool)
        executor = factory({"mcp_name": "fs", "tool_name": "read_file"})

        assert isinstance(executor, MCPToolExecutor)

    @pytest.mark.asyncio
    async def test_factory_executor_calls_tool(self):
        """工厂创建的执行体能正确调用 MCP 工具。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"
        mock_tool = AsyncMock(return_value={"content": "hello"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)
        pool.add("fs", mock_client)

        factory = create_mcp_node_factory(pool)
        executor = factory({"mcp_name": "fs", "tool_name": "read_file"})
        result = await executor({"args": {"path": "/tmp/test.txt"}})

        assert result == {"content": "hello"}

    def test_factory_missing_mcp_name_raises(self):
        """config 缺少 mcp_name 应抛出错误。"""
        pool = MCPClientPool()
        factory = create_mcp_node_factory(pool)

        with pytest.raises(MCPToolExecutorError, match="mcp_name"):
            factory({"tool_name": "read_file"})

    def test_factory_missing_tool_name_raises(self):
        """config 缺少 tool_name 应抛出错误。"""
        pool = MCPClientPool()
        mock_client = MagicMock()
        pool.add("fs", mock_client)
        factory = create_mcp_node_factory(pool)

        with pytest.raises(MCPToolExecutorError, match="tool_name"):
            factory({"mcp_name": "fs"})

    def test_factory_unknown_mcp_name_raises(self):
        """config 中 mcp_name 不在池中应抛出错误。"""
        pool = MCPClientPool()
        factory = create_mcp_node_factory(pool)

        with pytest.raises(MCPClientPoolError, match="not found"):
            factory({"mcp_name": "nonexistent", "tool_name": "read_file"})


# =========================================================================
# 4. register_mcp_tools 测试
# =========================================================================
class TestRegisterMCPTools:
    """自动发现 MCP 工具并注册到 NodeRegistry。"""

    @pytest.mark.asyncio
    async def test_register_discovers_tools(self):
        """自动发现 MCP 工具并注册为节点类型。"""
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry

        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"

        # 模拟 list_raw_tools 返回
        mock_tool1 = MagicMock()
        mock_tool1.name = "read_file"
        mock_tool2 = MagicMock()
        mock_tool2.name = "write_file"
        mock_client.list_raw_tools = AsyncMock(
            return_value=[mock_tool1, mock_tool2]
        )
        pool.add("fs", mock_client)

        registry = NodeRegistry()
        await register_mcp_tools(pool, registry)

        # 应注册 mcp__fs__read_file 和 mcp__fs__write_file
        assert registry.has_type("mcp__fs__read_file")
        assert registry.has_type("mcp__fs__write_file")

    @pytest.mark.asyncio
    async def test_register_creates_working_executors(self):
        """注册的工厂能创建可工作的执行体。"""
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry

        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"
        mock_tool = AsyncMock(return_value="file_content")
        mock_client.get_tool = AsyncMock(return_value=mock_tool)
        mock_raw_tool = MagicMock()
        mock_raw_tool.name = "read_file"
        mock_client.list_raw_tools = AsyncMock(return_value=[mock_raw_tool])
        pool.add("fs", mock_client)

        registry = NodeRegistry()
        await register_mcp_tools(pool, registry)

        executor = registry.create_executor("mcp__fs__read_file", {})
        result = await executor({"args": {"path": "/tmp/test.txt"}})
        assert result == "file_content"

    @pytest.mark.asyncio
    async def test_register_multiple_mcps(self):
        """多个 MCP 客户端的工具都能注册。"""
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry

        pool = MCPClientPool()

        # MCP 1: filesystem
        fs_client = MagicMock()
        fs_client.name = "fs"
        fs_tool = MagicMock()
        fs_tool.name = "read_file"
        fs_client.list_raw_tools = AsyncMock(return_value=[fs_tool])
        pool.add("fs", fs_client)

        # MCP 2: browser
        br_client = MagicMock()
        br_client.name = "browser"
        br_tool = MagicMock()
        br_tool.name = "screenshot"
        br_client.list_raw_tools = AsyncMock(return_value=[br_tool])
        pool.add("browser", br_client)

        registry = NodeRegistry()
        await register_mcp_tools(pool, registry)

        assert registry.has_type("mcp__fs__read_file")
        assert registry.has_type("mcp__browser__screenshot")


# =========================================================================
# 5. MCPWorkflowIntegration 端到端测试
# =========================================================================
class TestMCPWorkflowIntegration:
    """端到端：工作流 DSL 声明 MCP 节点 → Engine 构建 → 执行。"""

    @pytest.mark.asyncio
    async def test_mcp_node_in_workflow(self):
        """DSL 声明 mcp 类型节点，WorkflowEngine 能构建并执行。"""
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
        from yanzhiti.agents.decision_bus.variable_pool import VariablePool
        from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
        from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine

        # 准备 MCP 客户端池
        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"
        mock_tool = AsyncMock(return_value={"content": "hello world"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)
        mock_raw_tool = MagicMock()
        mock_raw_tool.name = "read_file"
        mock_client.list_raw_tools = AsyncMock(return_value=[mock_raw_tool])
        pool.add("fs", mock_client)

        # 准备 NodeRegistry + 注册 MCP 工具
        registry = NodeRegistry()
        await register_mcp_tools(pool, registry)

        # DSL 定义工作流
        dsl_yaml = """
name: mcp_read_workflow
nodes:
  - id: read_step
    type: mcp__fs__read_file
    config:
      mcp_name: fs
      tool_name: read_file
"""
        dsl = WorkflowDSL.from_yaml(dsl_yaml)

        # 构建 + 执行
        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        results = await engine.run(dag, {"args": {"path": "/tmp/test.txt"}})

        assert "read_step" in results
        assert results["read_step"]["content"] == "hello world"

    @pytest.mark.asyncio
    async def test_mcp_node_with_variable_reference(self):
        """MCP 节点结果可通过 {{node_id.field}} 引用。"""
        from yanzhiti.agents.decision_bus.node_registry import NodeRegistry
        from yanzhiti.agents.decision_bus.workflow_dsl import WorkflowDSL
        from yanzhiti.agents.decision_bus.workflow_engine import WorkflowEngine

        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.name = "fs"
        mock_tool = AsyncMock(return_value={"content": "file data"})
        mock_client.get_tool = AsyncMock(return_value=mock_tool)
        mock_raw_tool = MagicMock()
        mock_raw_tool.name = "read_file"
        mock_client.list_raw_tools = AsyncMock(return_value=[mock_raw_tool])
        pool.add("fs", mock_client)

        registry = NodeRegistry()
        await register_mcp_tools(pool, registry)

        dsl_yaml = """
name: mcp_var_workflow
nodes:
  - id: read_step
    type: mcp__fs__read_file
    config:
      mcp_name: fs
      tool_name: read_file
"""
        dsl = WorkflowDSL.from_yaml(dsl_yaml)
        engine = WorkflowEngine(registry=registry)
        dag = engine.build_dag(dsl)
        await engine.run(dag, {"args": {"path": "/tmp/test.txt"}})

        # 验证 VariablePool 中可通过引用获取结果
        pool_var = engine.variable_pool
        ref = pool_var.resolve_string("{{read_step.content}}")
        assert ref == "file data"