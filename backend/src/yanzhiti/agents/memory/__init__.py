# -*- coding: utf-8 -*-
"""Memory management module for YanZhiTi agents."""

from typing import TYPE_CHECKING

from .agent_md_manager import AgentMdManager
from .base_memory_manager import BaseMemoryManager
from .reme_light_memory_manager import ReMeLightMemoryManager
from .adbpg_memory_manager import (
    ADBPGMemoryManager,
)  # registers "adbpg" backend

# Proactive symbols are lazily re-exported via __getattr__ at runtime to
# avoid circular imports (proactive -> react_agent -> agents.memory loop).
# The TYPE_CHECKING block below satisfies static analysis tools (pylint, mypy).
if TYPE_CHECKING:  # pragma: no cover
    from .proactive import (
        ProactiveConfig,
        ProactiveQueryResult,
        ProactiveTask,
        enable_proactive_for_session,
        extract_content,
        generate_proactive_response,
        proactive_configs,
        proactive_tasks,
        proactive_trigger_loop,
    )

# 补充移植: EvoAgent 轻量记忆模块(零依赖, SQLite/心跳/记忆图)
from .mdrm import MDRMStore, MDRMGraph, MDRMNode, MDRMEdge
from .sqlite_store import SQLiteStore, Observation
from .heartbeat_memory import HeartbeatMemory, MemoryEvent

# OpenViking-inspired layered memory (L0/L1/L2 three-tier loading)
from .layered_store import LayeredMemoryStore, LayeredEntry
from .llm_summarizer import LLMSummarizer

# pylint: disable=undefined-all-variable
__all__ = [
    "AgentMdManager",
    "BaseMemoryManager",
    "ReMeLightMemoryManager",
    "ADBPGMemoryManager",
    # proactive symbols resolved lazily at runtime via __getattr__
    "ProactiveConfig",
    "ProactiveTask",
    "ProactiveQueryResult",
    "enable_proactive_for_session",
    "proactive_trigger_loop",
    "proactive_tasks",
    "proactive_configs",
    "generate_proactive_response",
    "extract_content",
    # EvoAgent 轻量记忆模块
    "MDRMStore",
    "MDRMGraph",
    "MDRMNode",
    "MDRMEdge",
    "SQLiteStore",
    "Observation",
    "HeartbeatMemory",
    "MemoryEvent",
    # OpenViking-inspired layered memory
    "LayeredMemoryStore",
    "LayeredEntry",
    "LLMSummarizer",
]

_PROACTIVE_EXPORTS = {
    "ProactiveConfig",
    "ProactiveTask",
    "ProactiveQueryResult",
    "enable_proactive_for_session",
    "proactive_trigger_loop",
    "proactive_tasks",
    "proactive_configs",
    "generate_proactive_response",
    "extract_content",
}


def __getattr__(name: str):
    if name in _PROACTIVE_EXPORTS:
        from . import proactive as _proactive  # noqa: PLC0415

        return getattr(_proactive, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
