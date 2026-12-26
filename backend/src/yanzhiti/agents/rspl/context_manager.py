# -*- coding: utf-8 -*-
"""RSPL resource context manager.

Manages resource injection and access within agent contexts.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from .resource import ResourceEntity, ResourceLifecycle
from .registry import ResourceRegistry, ResourceNotFoundError


@dataclass
class AgentContext:
    """Records the relationship between an agent and the resources it uses."""

    agent_id: str
    resource_ids: set = field(default_factory=set)
    injected_resources: Dict[str, Any] = field(default_factory=dict)


class ResourceContextManager:
    """Manages resource lifecycle within agent contexts."""

    def __init__(self, registry: ResourceRegistry):
        self._registry = registry
        self._agent_contexts: Dict[str, AgentContext] = {}

    @contextmanager
    def use_resource(self, agent_id: str, resource_id: str):
        resource = self._registry.get(resource_id)

        if resource.lifecycle in (
            ResourceLifecycle.RETIRED, ResourceLifecycle.DEPRECATED,
        ):
            raise ResourceNotFoundError(
                f"资源不可用: {resource_id} (状态: {resource.lifecycle.value})"
            )

        ctx = self._get_or_create_agent_context(agent_id)
        ctx.resource_ids.add(resource_id)
        ctx.injected_resources[resource_id] = resource

        try:
            yield resource
        finally:
            if resource_id in ctx.injected_resources:
                del ctx.injected_resources[resource_id]

    @contextmanager
    def use_resources(self, agent_id: str, resource_ids: list):
        resources = {}
        ctx = self._get_or_create_agent_context(agent_id)

        for rid in resource_ids:
            resource = self._registry.get(rid)
            if resource.lifecycle not in (
                ResourceLifecycle.RETIRED, ResourceLifecycle.DEPRECATED,
            ):
                resources[rid] = resource
                ctx.resource_ids.add(rid)
                ctx.injected_resources[rid] = resource

        try:
            yield resources
        finally:
            for rid in resource_ids:
                if rid in ctx.injected_resources:
                    del ctx.injected_resources[rid]

    def inject_to_context(self, agent_id: str, resource_id: str) -> ResourceEntity:
        resource = self._registry.get(resource_id)
        ctx = self._get_or_create_agent_context(agent_id)
        ctx.resource_ids.add(resource_id)
        ctx.injected_resources[resource_id] = resource
        return resource

    def remove_from_context(self, agent_id: str, resource_id: str) -> bool:
        ctx = self._agent_contexts.get(agent_id)
        if ctx is None:
            return False
        ctx.resource_ids.discard(resource_id)
        ctx.injected_resources.pop(resource_id, None)
        return True

    def get_agent_context(self, agent_id: str) -> Optional[AgentContext]:
        return self._agent_contexts.get(agent_id)

    def list_agent_resources(self, agent_id: str) -> list:
        ctx = self._agent_contexts.get(agent_id)
        if ctx is None:
            return []
        return list(ctx.resource_ids)

    def update_context(self, agent_id: str, updates: Dict[str, Any]) -> None:
        ctx = self._get_or_create_agent_context(agent_id)
        for resource_id, data in updates.items():
            if resource_id in ctx.injected_resources:
                resource = ctx.injected_resources[resource_id]
                if hasattr(resource, "state"):
                    resource.state.update(data)

    def _get_or_create_agent_context(self, agent_id: str) -> AgentContext:
        if agent_id not in self._agent_contexts:
            self._agent_contexts[agent_id] = AgentContext(agent_id=agent_id)
        return self._agent_contexts[agent_id]
