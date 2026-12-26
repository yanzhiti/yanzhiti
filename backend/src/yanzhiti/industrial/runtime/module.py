# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Base module abstraction for all industrial AI modules.

Every module (anomaly, rag, edge, safety, enterprise, skill_creator)
inherits from BaseModule, providing consistent lifecycle management,
health checks, and event bus integration.
"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any

from loguru import logger

from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus


class ModuleState(StrEnum):
    """Module lifecycle states."""
    CREATED = "created"
    INITIALIZING = "initializing"
    READY = "ready"
    RUNNING = "running"
    DEGRADED = "degraded"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


class HealthStatus:
    """Health check result."""

    def __init__(
        self,
        healthy: bool,
        module_name: str,
        details: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> None:
        self.healthy = healthy
        self.module_name = module_name
        self.details = details or {}
        self.error = error
        self.timestamp = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "module": self.module_name,
            "healthy": self.healthy,
            "details": self.details,
            "error": self.error,
            "timestamp": self.timestamp,
        }


class BaseModule(ABC):
    """Abstract base class for all industrial AI modules.

    Provides:
    - Lifecycle management (initialize, start, stop)
    - Health monitoring
    - Event bus integration
    - Metrics collection
    - Error handling
    """

    def __init__(self, name: str, config: Any | None = None) -> None:
        self.name = name
        self.config = config
        self.state = ModuleState.CREATED
        self._event_bus: EventBus | None = None
        self._start_time: float | None = None
        self._metrics: dict[str, Any] = {}
        self._error: str | None = None

    @property
    def event_bus(self) -> EventBus:
        if self._event_bus is None:
            self._event_bus = get_event_bus()
        return self._event_bus

    @event_bus.setter
    def event_bus(self, bus: EventBus) -> None:
        self._event_bus = bus

    @property
    def uptime_seconds(self) -> float:
        if self._start_time is None:
            return 0.0
        return time.time() - self._start_time

    async def initialize(self) -> None:
        """Initialize the module (load models, connect to services, etc.)."""
        if self.state != ModuleState.CREATED:
            logger.warning(f"Module {self.name} already initialized (state={self.state})")
            return

        self.state = ModuleState.INITIALIZING
        logger.info(f"Initializing module: {self.name}")

        try:
            await self._on_initialize()
            self.state = ModuleState.READY
            logger.info(f"Module {self.name} initialized successfully")
        except Exception as e:
            self.state = ModuleState.ERROR
            self._error = str(e)
            logger.error(f"Failed to initialize module {self.name}: {e}", exc_info=True)
            raise

    async def start(self) -> None:
        """Start the module (begin processing requests)."""
        if self.state not in (ModuleState.READY, ModuleState.STOPPED):
            logger.warning(f"Cannot start module {self.name} from state {self.state}")
            return

        self._start_time = time.time()
        self.state = ModuleState.RUNNING
        logger.info(f"Starting module: {self.name}")

        try:
            await self._on_start()
            await self.event_bus.publish(
                Event(event_type=EventType.SYSTEM_STARTED, source=self.name)
            )
            logger.info(f"Module {self.name} started successfully")
        except Exception as e:
            self.state = ModuleState.ERROR
            self._error = str(e)
            logger.error(f"Failed to start module {self.name}: {e}", exc_info=True)
            raise

    async def stop(self) -> None:
        """Stop the module gracefully."""
        if self.state not in (ModuleState.RUNNING, ModuleState.DEGRADED):
            return

        self.state = ModuleState.STOPPING
        logger.info(f"Stopping module: {self.name}")

        try:
            await self._on_stop()
            self.state = ModuleState.STOPPED
            await self.event_bus.publish(
                Event(event_type=EventType.SYSTEM_STOPPED, source=self.name)
            )
            logger.info(f"Module {self.name} stopped successfully")
        except Exception as e:
            self.state = ModuleState.ERROR
            self._error = str(e)
            logger.error(f"Error stopping module {self.name}: {e}", exc_info=True)

    async def health_check(self) -> HealthStatus:
        """Check module health."""
        try:
            details = await self._on_health_check()
            healthy = self.state in (ModuleState.READY, ModuleState.RUNNING)
            return HealthStatus(
                healthy=healthy,
                module_name=self.name,
                details=details or {},
                error=self._error,
            )
        except Exception as e:
            return HealthStatus(
                healthy=False,
                module_name=self.name,
                error=str(e),
            )

    def get_metrics(self) -> dict[str, Any]:
        """Get module metrics."""
        return {
            "name": self.name,
            "state": self.state.value,
            "uptime_seconds": self.uptime_seconds,
            **self._metrics,
        }

    # --- Abstract methods for subclasses ---

    @abstractmethod
    async def _on_initialize(self) -> None:
        """Subclass-specific initialization logic."""
        ...

    @abstractmethod
    async def _on_start(self) -> None:
        """Subclass-specific start logic."""
        ...

    @abstractmethod
    async def _on_stop(self) -> None:
        """Subclass-specific stop logic."""
        ...

    @abstractmethod
    async def _on_health_check(self) -> dict[str, Any]:
        """Subclass-specific health check logic."""
        ...
