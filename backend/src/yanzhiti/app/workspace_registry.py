# -*- coding: utf-8 -*-
"""WorkspaceRegistry — creates bootstrapped ``Workspace`` instances with tenant isolation.

Extends ``MultiAgentManager`` with:
- ``app_services`` reference (cross-workspace shared)
- ``bootstrap_plugins_kwargs`` — the 5 built-in class lists discovered
  once at lifespan startup, injected into each new Workspace
- Tenant-aware workspace creation and isolation

The parent's ``Workspace`` creation is overridden to produce fully
bootstrapped instances.  All other behaviour (lazy loading, hot reload,
parallel startup) is inherited unchanged.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from .multi_agent_manager import MultiAgentManager
from ..tenancy import get_tenant_workspace_dir
from ..tenancy.context import get_current_tenant_id

logger = logging.getLogger(__name__)


class WorkspaceRegistry(MultiAgentManager):
    """MultiAgentManager that creates bootstrapped ``Workspace`` instances with tenant isolation."""

    def __init__(
        self,
        *,
        app_services: Any = None,
        bootstrap_plugins_kwargs: dict[str, Any] | None = None,
    ) -> None:
        super().__init__()
        self.app_services = app_services
        self._bootstrap_kwargs = bootstrap_plugins_kwargs or {}

    def _create_workspace(
        self,
        agent_id: str,
        workspace_dir: str,
        tenant_id: Optional[str] = None,
    ) -> Any:
        """Override to run bootstrap_plugins after creation with tenant-aware paths."""
        from .workspace import Workspace

        # Use tenant-aware workspace path if tenant_id is provided
        if tenant_id is None:
            tenant_id = get_current_tenant_id()

        # Ensure workspace_dir is tenant-scoped
        tenant_workspace_dir = get_tenant_workspace_dir(tenant_id, agent_id)
        workspace = Workspace(agent_id=agent_id, workspace_dir=str(tenant_workspace_dir))
        if self._bootstrap_kwargs:
            workspace.bootstrap_plugins(**self._bootstrap_kwargs)
        if self.app_services is not None:
            workspace.set_app_services(self.app_services)
        return workspace

    async def get_agent(
        self,
        agent_id: str,
        tenant_id: Optional[str] = None,
    ) -> Any:
        """Get agent workspace by ID with tenant isolation.

        If tenant_id is not provided, uses the current tenant context.
        """
        if tenant_id is None:
            tenant_id = get_current_tenant_id()

        # Fast path: already loaded (no lock)
        cache_key = f"{tenant_id}:{agent_id}"
        if cache_key in self.agents:
            logger.debug(f"Returning cached agent: {cache_key}")
            return self.agents[cache_key]

        should_start = False
        event = None
        agent_ref = None

        async with self._lock:
            # Re-check under lock
            if cache_key in self.agents:
                logger.debug(f"Returning cached agent: {cache_key}")
                return self.agents[cache_key]

            if cache_key in self._pending_starts:
                # Another task is already starting this agent; wait for it
                event = self._pending_starts[cache_key]
            else:
                # We are the first caller — validate config and claim startup
                from ..config import load_config

                config = load_config()
                if agent_id not in config.agents.profiles:
                    from ..exceptions import ConfigurationException
                    raise ConfigurationException(
                        config_key="agent",
                        message=(
                            f"Agent '{agent_id}' not found in configuration. "
                            f"Available agents: {list(config.agents.profiles.keys())}"
                        ),
                    )
                agent_ref = config.agents.profiles[agent_id]
                # Verify agent belongs to the requested tenant
                if getattr(agent_ref, "tenant_id", None) != tenant_id:
                    # For backward compatibility, allow default tenant agents to be accessed
                    # by any tenant if they don't have explicit tenant_id
                    if getattr(agent_ref, "tenant_id", None) is not None:
                        from ..exceptions import ConfigurationException
                        raise ConfigurationException(
                            config_key="agent",
                            message=f"Agent '{agent_id}' does not belong to tenant '{tenant_id}'",
                        )
                event = asyncio.Event()
                self._pending_starts[cache_key] = event
                should_start = True

        if not should_start:
            # Wait for the in-progress startup to finish
            await event.wait()
            if cache_key in self.agents:
                logger.debug(f"Returning cached agent: {cache_key}")
                return self.agents[cache_key]
            from ..exceptions import ConfigurationException
            raise ConfigurationException(
                config_key="agent",
                message=f"Agent '{agent_id}' failed to initialize",
            )

        # We are the starter — create outside the lock for parallelism
        import time

        t0 = time.perf_counter()
        logger.debug(f"Creating new workspace: {cache_key}")

        instance = self._create_workspace(
            agent_id=agent_id,
            workspace_dir=agent_ref.workspace_dir,
            tenant_id=tenant_id,
        )

        try:
            await instance.start()
            instance.set_manager(self)

            async with self._lock:
                self.agents[cache_key] = instance

            elapsed = time.perf_counter() - t0
            logger.debug(
                f"Workspace created and started: {cache_key} "
                f"({elapsed:.3f}s)",
            )

            # Fire workspace_created hooks so plugins can provision
            # skills / config into the newly created workspace.
            await self._fire_workspace_created_hooks(
                {
                    "agent_id": agent_id,
                    "tenant_id": tenant_id,
                    "workspace_dir": str(agent_ref.workspace_dir),
                },
            )

            return instance
        except Exception as e:
            logger.error(f"Failed to start workspace {cache_key}: {e}")
            raise
        finally:
            # Always clean up pending state and signal waiters
            async with self._lock:
                self._pending_starts.pop(cache_key, None)
            event.set()

    def list_agents_for_tenant(self, tenant_id: str) -> list[str]:
        """List all loaded agent IDs for a specific tenant."""
        prefix = f"{tenant_id}:"
        return [aid for aid in self.agents.keys() if aid.startswith(prefix)]

    async def stop_agent(self, agent_id: str, tenant_id: Optional[str] = None) -> bool:
        """Stop a specific agent instance for a tenant."""
        if tenant_id is None:
            tenant_id = get_current_tenant_id()

        cache_key = f"{tenant_id}:{agent_id}"
        async with self._lock:
            if cache_key not in self.agents:
                logger.warning(f"Agent not running: {cache_key}")
                return False

            instance = self.agents[cache_key]
            await instance.stop()
            del self.agents[cache_key]
            logger.info(f"Agent stopped and removed: {cache_key}")
            return True

    async def stop_all(self):
        """Stop all agent instances concurrently."""
        logger.info(f"Stopping all agents ({len(self.agents)} running)...")

        await self.cancel_all_cleanup_tasks()

        async def _stop_one(cache_key: str, instance: Any):
            try:
                await instance.stop()
                logger.debug(f"Agent stopped: {cache_key}")
            except Exception as e:
                logger.error(f"Error stopping agent {cache_key}: {e}")

        await asyncio.gather(
            *(_stop_one(aid, inst) for aid, inst in self.agents.items()),
        )

        self.agents.clear()
        logger.info("All agents stopped")