# -*- coding: utf-8 -*-
"""MCP-Workflow 集成模块（P1a —— 对齐 Astron MCP 原生节点）。

设计目标：
  - MCPToolExecutor: 将 MCP 工具调用封装为 DAG 节点执行体
  - MCPClientPool: 管理 MCP 客户端实例的生命周期
  - create_mcp_node_factory: 生成兼容 NodeRegistry 的 MCP 节点工厂
  - register_mcp_tools: 自动发现 MCP 工具并注册为节点类型
  - 端到端：DSL 声明 mcp__{name}__{tool} 节点 → WorkflowEngine 构建 → 执行
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List

from .node_registry import NodeRegistry

logger = logging.getLogger(__name__)


# =========================================================================
# 异常类型
# =========================================================================

class MCPToolExecutorError(Exception):
    """MCP 工具执行体错误。"""


class MCPClientPoolError(Exception):
    """MCP 客户端池错误。"""


# =========================================================================
# MCPToolExecutor
# =========================================================================

class MCPToolExecutor:
    """将 MCP 工具调用封装为 DAG 节点执行体。

    用法::

        executor = MCPToolExecutor(client, "read_file")
        result = await executor({"args": {"path": "/tmp/test.txt"}})

    参数:
        client: MCPClient 实例（或兼容的 mock 对象）。
        tool_name: 要调用的 MCP 工具名称。
    """

    def __init__(self, client: Any, tool_name: str) -> None:
        self._client = client
        self._tool_name = tool_name

    async def __call__(self, task: dict) -> Any:
        """执行 MCP 工具调用。

        task 格式支持两种：
          - {"args": {"key": "value"}} —— 推荐，明确参数
          - {"key": "value"} —— 扁平格式，自动提取非保留键
        """
        try:
            tool = await self._client.get_tool(self._tool_name)
        except Exception as exc:
            raise MCPToolExecutorError(
                f"Failed to get MCP tool '{self._tool_name}': {exc}"
            ) from exc

        # 提取参数
        if "args" in task:
            kwargs = task["args"]
        else:
            # 扁平格式：排除保留键
            reserved = {"args", "mcp_name", "tool_name"}
            kwargs = {k: v for k, v in task.items() if k not in reserved}

        try:
            result = await tool(**kwargs)
        except Exception as exc:
            raise MCPToolExecutorError(
                f"MCP tool '{self._tool_name}' execution failed: {exc}"
            ) from exc

        return result

    def __repr__(self) -> str:
        client_name = getattr(self._client, "name", repr(self._client))
        return f"MCPToolExecutor(client={client_name!r}, tool={self._tool_name!r})"


# =========================================================================
# MCPClientPool
# =========================================================================

class MCPClientPool:
    """MCP 客户端池 —— 管理多个 MCPClient 实例的生命周期。

    用法::

        pool = MCPClientPool()
        pool.add("filesystem", fs_client)
        pool.add("browser", br_client)
        await pool.connect_all()  # 连接所有有状态客户端
        # ... 使用 ...
        await pool.close_all()    # 关闭所有有状态客户端
    """

    def __init__(self) -> None:
        self._clients: Dict[str, Any] = {}

    def add(self, name: str, client: Any) -> None:
        """添加 MCP 客户端（同名覆盖）。"""
        self._clients[name] = client

    def get(self, name: str) -> Any:
        """获取 MCP 客户端，不存在则抛出 MCPClientPoolError。"""
        if name not in self._clients:
            raise MCPClientPoolError(
                f"MCP client '{name}' not found in pool. "
                f"Available: {list(self._clients.keys())}"
            )
        return self._clients[name]

    def remove(self, name: str) -> None:
        """移除 MCP 客户端，不存在则抛出 MCPClientPoolError。"""
        if name not in self._clients:
            raise MCPClientPoolError(
                f"MCP client '{name}' not found in pool. "
                f"Available: {list(self._clients.keys())}"
            )
        del self._clients[name]

    def has_client(self, name: str) -> bool:
        """检查客户端是否存在。"""
        return name in self._clients

    def list_clients(self) -> List[str]:
        """列出所有已注册的客户端名称。"""
        return list(self._clients.keys())

    async def connect_all(self) -> None:
        """连接所有有状态（stateful）客户端。"""
        for name, client in self._clients.items():
            if getattr(client, "is_stateful", False):
                try:
                    await client.connect()
                    logger.info("MCP client '%s' connected.", name)
                except Exception as exc:
                    logger.error("Failed to connect MCP client '%s': %s", name, exc)
                    raise

    async def close_all(self) -> None:
        """关闭所有有状态（stateful）客户端。"""
        for name, client in self._clients.items():
            if getattr(client, "is_stateful", False):
                try:
                    await client.close()
                    logger.info("MCP client '%s' closed.", name)
                except Exception as exc:
                    logger.error("Failed to close MCP client '%s': %s", name, exc)


# =========================================================================
# MCP 节点工厂
# =========================================================================

def create_mcp_node_factory(
    pool: MCPClientPool,
) -> Callable[[dict], MCPToolExecutor]:
    """创建兼容 NodeRegistry 的 MCP 节点工厂。

    工厂从 config 中读取 mcp_name 和 tool_name，
    从 pool 中获取对应的 MCPClient，创建 MCPToolExecutor。

    用法::

        factory = create_mcp_node_factory(pool)
        registry.register("mcp__fs__read_file", factory)
        executor = registry.create_executor("mcp__fs__read_file", {
            "mcp_name": "fs", "tool_name": "read_file"
        })
    """

    def mcp_factory(config: dict) -> MCPToolExecutor:
        mcp_name = config.get("mcp_name")
        tool_name = config.get("tool_name")

        if not mcp_name:
            raise MCPToolExecutorError(
                "MCP node config missing 'mcp_name' field."
            )
        if not tool_name:
            raise MCPToolExecutorError(
                "MCP node config missing 'tool_name' field."
            )

        client = pool.get(mcp_name)
        return MCPToolExecutor(client, tool_name)

    return mcp_factory


# =========================================================================
# 自动发现 + 注册
# =========================================================================

async def register_mcp_tools(
    pool: MCPClientPool,
    registry: NodeRegistry,
    prefix: str = "mcp",
) -> List[str]:
    """自动发现所有 MCP 客户端的工具并注册为节点类型。

    节点类型命名规则：``{prefix}__{mcp_name}__{tool_name}``

    例如：``mcp__filesystem__read_file``

    参数:
        pool: MCP 客户端池。
        registry: 节点类型注册表。
        prefix: 节点类型前缀，默认 "mcp"。

    返回:
        注册的节点类型名称列表。
    """
    registered: List[str] = []

    for mcp_name, client in pool._clients.items():
        try:
            raw_tools = await client.list_raw_tools()
        except Exception as exc:
            logger.warning(
                "Failed to list tools from MCP '%s': %s", mcp_name, exc
            )
            continue

        for tool in raw_tools:
            node_type = f"{prefix}__{mcp_name}__{tool.name}"
            # 闭包捕获 client 和 tool.name
            _client = client
            _tool_name = tool.name

            def _make_factory(c: Any, t: str) -> Callable[[dict], MCPToolExecutor]:
                def factory(config: dict) -> MCPToolExecutor:
                    return MCPToolExecutor(c, t)
                return factory

            registry.register(node_type, _make_factory(_client, _tool_name))
            registered.append(node_type)
            logger.debug("Registered MCP node type: %s", node_type)

    logger.info(
        "Registered %d MCP tool nodes from %d clients.",
        len(registered),
        len(pool._clients),
    )
    return registered