# -*- coding: utf-8 -*-
"""RSPL - Resource Substrate Protocol Layer 资源基底协议层.

Port of the resource management module from Autogenesis Protocol (AGP).

Design principles:
1. RSPL defines 5 resource types: Prompt, Agent, Tool, Environment, Memory.
2. Each resource has: type, state, lifecycle, version, evolvable flag.
3. Resources are passive - no optimization logic, only state management.
4. All changes go through versioned interfaces.
5. Full lifecycle: create -> register -> active -> deprecate -> retire.
6. Full version lineage supports rollback.

Example:
    >>> from yanzhiti.agents.rspl import ResourceRegistry, PromptResource
    >>> reg = ResourceRegistry()
    >>> p = PromptResource(id="", name="greet", template="Hello $name")
    >>> rid = reg.register(p)
    >>> reg.get(rid).render({"name": "World"})
    'Hello World'
"""
from .resource import (
    ResourceType, ResourceLifecycle, ResourceVersion,
    ResourceEntity, ResourceCollection,
)
from .version import VersionManager, VersionInfo
from .registry import (
    ResourceRegistry, ResourceNotFoundError,
    LifecycleTransitionError, VersionNotFoundError,
)
from .context_manager import ResourceContextManager, AgentContext
from .prompt_resource import PromptResource, PromptVariant
from .tool_resource import ToolResource, ToolSchema, ValidationError
from .memory_resource import MemoryResource, MemoryEntry, CapacityError

__all__ = [
    "ResourceType", "ResourceLifecycle", "ResourceVersion",
    "ResourceEntity", "ResourceCollection",
    "VersionManager", "VersionInfo",
    "ResourceRegistry", "ResourceNotFoundError",
    "LifecycleTransitionError", "VersionNotFoundError",
    "ResourceContextManager", "AgentContext",
    "PromptResource", "PromptVariant",
    "ToolResource", "ToolSchema", "ValidationError",
    "MemoryResource", "MemoryEntry", "CapacityError",
]
