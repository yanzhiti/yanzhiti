# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Event-driven communication system for inter-module coordination.

Provides a lightweight event bus for publish-subscribe messaging
between platform modules, enabling loose coupling and async processing.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum, StrEnum
from typing import Any

from loguru import logger


class EventType(StrEnum):
    """Standard event types across the platform."""

    # Anomaly events
    ANOMALY_DETECTED = "anomaly.detected"
    ANOMALY_MODEL_TRAINED = "anomaly.model_trained"
    ANOMALY_MODEL_DEPLOYED = "anomaly.model_deployed"

    # RAG events
    RAG_INDEX_UPDATED = "rag.index_updated"
    RAG_QUERY_RECEIVED = "rag.query_received"
    RAG_QUERY_COMPLETED = "rag.query_completed"
    RAG_RESPONSE_GENERATED = "rag.response_generated"
    RAG_DOCUMENT_ADDED = "rag.document_added"

    # Edge events
    EDGE_MODEL_EXPORTED = "edge.model_exported"
    EDGE_MODEL_OPTIMIZED = "edge.model_optimized"
    EDGE_MODEL_DEPLOYED = "edge.model_deployed"
    EDGE_DEVICE_ONLINE = "edge.device_online"
    EDGE_DEVICE_OFFLINE = "edge.device_offline"

    # Safety events
    SAFETY_ALERT_RAISED = "safety.alert_raised"
    SAFETY_POLICY_VIOLATION = "safety.policy_violation"
    SAFETY_SANDBOX_VIOLATION = "safety.sandbox_violation"

    # Workflow events
    WORKFLOW_CREATED = "workflow.created"
    WORKFLOW_UPDATED = "workflow.updated"
    WORKFLOW_DELETED = "workflow.deleted"
    WORKFLOW_EXECUTED = "workflow.executed"
    WORKFLOW_IMPORTED = "workflow.imported"
    WORKFLOW_TEMPLATE_PUBLISHED = "workflow.template_published"

    # System events
    SYSTEM_STARTED = "system.started"
    SYSTEM_STOPPED = "system.stopped"
    SYSTEM_ERROR = "system.error"
    MODULE_HEALTH_CHECK = "module.health_check"


@dataclass
class Event:
    """Immutable event object for the event bus."""

    event_type: EventType | str
    payload: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    source: str = ""
    correlation_id: str | None = None

    def __post_init__(self) -> None:
        if not self.source:
            val = self.event_type.value if isinstance(self.event_type, Enum) else self.event_type
            self.source = val.split(".")[0]


# Type alias for event handlers
EventHandler = Callable[[Event], Coroutine[Any, Any, None]]


class EventBus:
    """Lightweight async event bus for inter-module communication.

    Supports:
    - Subscribe/unsubscribe to specific event types
    - Wildcard subscriptions (all events)
    - Async handler execution
    - Error isolation (one handler failure doesn't affect others)
    """

    def __init__(self) -> None:
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self._wildcard_handlers: list[EventHandler] = []
        self._history: list[Event] = []
        self._max_history: int = 1000

    def _evt_key(self, event_type: EventType | str) -> str:
        """Normalize event type to string key."""
        return event_type.value if isinstance(event_type, Enum) else event_type

    def subscribe(self, event_type: EventType | str, handler: EventHandler) -> None:
        """Subscribe a handler to a specific event type."""
        key = self._evt_key(event_type)
        if handler not in self._handlers[key]:
            self._handlers[key].append(handler)
            logger.debug(f"Handler {handler.__name__} subscribed to {key}")

    def subscribe_all(self, handler: EventHandler) -> None:
        """Subscribe a handler to ALL event types."""
        if handler not in self._wildcard_handlers:
            self._wildcard_handlers.append(handler)
            logger.debug(f"Wildcard handler {handler.__name__} registered")

    def unsubscribe(self, event_type: EventType | str, handler: EventHandler) -> None:
        """Unsubscribe a handler from a specific event type."""
        key = self._evt_key(event_type)
        if key in self._handlers and handler in self._handlers[key]:
            self._handlers[key].remove(handler)
            logger.debug(f"Handler {handler.__name__} unsubscribed from {key}")

    def _store_history(self, event: Event) -> None:
        """Store event in history with max-size enforcement."""
        self._history.append(event)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]

    def _get_handlers(self, event: Event) -> list[EventHandler]:
        """Get all handlers (specific + wildcard) for an event type."""
        key = self._evt_key(event.event_type)
        handlers = list(self._handlers.get(key, []))
        handlers.extend(self._wildcard_handlers)
        return handlers

    async def publish(self, event: Event) -> None:
        """Publish an event to all subscribed handlers (async)."""
        self._store_history(event)
        handlers = self._get_handlers(event)

        if not handlers:
            logger.debug(f"No handlers for event {self._evt_key(event.event_type)}")
            return

        # Execute all handlers concurrently with error isolation
        tasks = [self._safe_execute(handler, event) for handler in handlers]
        await asyncio.gather(*tasks)

    def publish_sync(self, event: Event) -> None:
        """Publish an event synchronously (for use in sync contexts).

        Stores the event in history and attempts to schedule async handler
        execution. If no event loop is running, only history storage is
        performed (fire-and-forget).
        """
        self._store_history(event)
        handlers = self._get_handlers(event)

        if not handlers:
            logger.debug(f"No handlers for event {self._evt_key(event.event_type)}")
            return

        # Try to schedule async handler execution in a running event loop
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._dispatch_handlers(handlers, event))
        except RuntimeError:
            # No running event loop — handlers skipped, history preserved
            logger.debug(
                f"No event loop running, handlers skipped for event "
                f"{self._evt_key(event.event_type)}"
            )

    async def _dispatch_handlers(
        self, handlers: list[EventHandler], event: Event
    ) -> None:
        """Dispatch handlers concurrently (helper for publish_sync)."""
        tasks = [self._safe_execute(handler, event) for handler in handlers]
        await asyncio.gather(*tasks)

    async def _safe_execute(self, handler: EventHandler, event: Event) -> None:
        """Execute handler with error isolation."""
        try:
            await handler(event)
        except Exception as e:
            logger.error(
                f"Handler {handler.__name__} failed for event "
                f"{self._evt_key(event.event_type)}: {e}",
                exc_info=True,
            )

    def get_history(
        self,
        event_type: EventType | str | None = None,
        limit: int = 100,
    ) -> list[Event]:
        """Get event history, optionally filtered by type."""
        events = self._history
        if event_type:
            key = self._evt_key(event_type)
            events = [e for e in events if self._evt_key(e.event_type) == key]
        return events[-limit:]

    def clear_history(self) -> None:
        """Clear event history."""
        self._history.clear()


# Global event bus singleton
_event_bus: EventBus | None = None


def get_event_bus() -> EventBus:
    """Get the global event bus instance."""
    global _event_bus
    if _event_bus is None:
        _event_bus = EventBus()
    return _event_bus
