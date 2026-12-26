# -*- coding: utf-8 -*-
"""XINGZIER-CODE - System Autonomous Coder.

Headless code automation agent based on Claude Code architecture.
"""

from .protocol import (
    XCPTask,
    XCPConfig,
    XCPContext,
    TaskType,
    TaskStatus,
    TaskPriority,
    XCPAgentMode,
    parse_task_file,
    create_task_response,
)
from .tools import (
    CodeReader,
    CodeSearcher,
    CodePatcher,
    BashRunner,
    TestRunner,
    GitManager,
    ToolResult,
    ToolDefinition,
    create_tool_registry,
)
from .agent import (
    XINGZIERCODEAgent,
    AgentFactory,
    AgentConfig,
    AgentStatus,
    AgentMetrics,
    LocalModelFallback,
)
from .daemon import (
    XINGZIERCODEDaemon,
    TaskCreator,
    run_daemon,
)

__all__ = [
    "XCPTask",
    "XCPConfig",
    "XCPContext",
    "TaskType",
    "TaskStatus",
    "TaskPriority",
    "XCPAgentMode",
    "parse_task_file",
    "create_task_response",
    "CodeReader",
    "CodeSearcher",
    "CodePatcher",
    "BashRunner",
    "TestRunner",
    "GitManager",
    "ToolResult",
    "ToolDefinition",
    "create_tool_registry",
    "XINGZIERCODEAgent",
    "AgentFactory",
    "AgentConfig",
    "AgentStatus",
    "AgentMetrics",
    "LocalModelFallback",
    "XINGZIERCODEDaemon",
    "TaskCreator",
    "run_daemon",
]

__version__ = "0.1.0"
