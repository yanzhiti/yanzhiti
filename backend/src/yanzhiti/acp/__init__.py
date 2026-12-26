# -*- coding: utf-8 -*-
"""最小 ACP（Agent Client Protocol）服务端。

范围：JSON-RPC 2.0 over stdio 的 4 个方法子集 —— ``initialize`` /
``session/new`` / ``session/prompt`` / ``session/cancel``。

与既有实现的关系：
- ``yanzhiti/agents/acp/server.py`` 是**完整** ACP agent（依赖 ``acp`` 包 + Workspace
  生命周期，能力等同 Web 控制台）；
- 本包是**零依赖**的最小实现，用于嵌入式/测试与外部工具快速接入，不新造对话引擎：
  它只把请求转给既有 agent（``yanzhiti.agents.react_agent.YanZhiTiAgent`` 的
  ``reply_stream`` 或任何同形状对象），自身不含任何模型调用。

详见 ``docs/acp.md``。
"""

from __future__ import annotations

from .adapters import AgentAdapter, ReactAgentAdapter
from .protocol import (
    ERR_INTERNAL,
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    ERR_PARSE,
    JsonRpcError,
)
from .server import AcpServer, SUPPORTED_METHODS

__all__ = [
    "AcpServer",
    "SUPPORTED_METHODS",
    "AgentAdapter",
    "ReactAgentAdapter",
    "JsonRpcError",
    "ERR_PARSE",
    "ERR_INVALID_PARAMS",
    "ERR_METHOD_NOT_FOUND",
    "ERR_INTERNAL",
]
