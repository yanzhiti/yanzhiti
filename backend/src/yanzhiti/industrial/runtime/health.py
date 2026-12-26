# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Health check and graceful shutdown for the Industrial AI Platform.

Provides:
- /health endpoint data (liveness, readiness)
- Module health status aggregation
- Graceful shutdown with timeout and resource cleanup
"""

from __future__ import annotations

import asyncio
import signal
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from loguru import logger

# ── Health status ─────────────────────────────────────────────────────

class HealthStatus(StrEnum):
    """Health check status values."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    STARTING = "starting"


@dataclass
class HealthCheckResult:
    """Result of a single health check."""
    name: str
    status: HealthStatus
    message: str = ""
    latency_ms: float = 0.0
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class PlatformHealth:
    """Aggregated platform health status."""
    status: HealthStatus = HealthStatus.STARTING
    version: str = "0.1.0"
    uptime_seconds: float = 0.0
    modules: list[HealthCheckResult] = field(default_factory=list)
    timestamp: float = field(default_factory=time.time)

    _start_time: float = field(default_factory=time.time, repr=False)

    def compute_status(self) -> None:
        """Compute overall status from module results."""
        self.uptime_seconds = time.time() - self._start_time
        if not self.modules:
            self.status = HealthStatus.STARTING
            return

        statuses = {m.status for m in self.modules}
        if HealthStatus.UNHEALTHY in statuses:
            self.status = HealthStatus.UNHEALTHY
        elif HealthStatus.DEGRADED in statuses:
            self.status = HealthStatus.DEGRADED
        else:
            self.status = HealthStatus.HEALTHY

    def to_dict(self) -> dict[str, Any]:
        """Serialize for API response."""
        self.compute_status()
        return {
            "status": self.status.value,
            "version": self.version,
            "uptime_seconds": round(self.uptime_seconds, 1),
            "timestamp": self.timestamp,
            "modules": [
                {
                    "name": m.name,
                    "status": m.status.value,
                    "message": m.message,
                    "latency_ms": round(m.latency_ms, 2),
                }
                for m in self.modules
            ],
        }


# ── Health checker ────────────────────────────────────────────────────

class HealthChecker:
    """Perform health checks on platform modules."""

    def __init__(self) -> None:
        self._checks: dict[str, Any] = {}

    def register(self, name: str, check_fn: Any) -> None:
        """Register a health check function.

        The check_fn should return HealthCheckResult or raise on failure.
        """
        self._checks[name] = check_fn

    async def check_all(self) -> PlatformHealth:
        """Run all registered health checks."""
        health = PlatformHealth()
        for name, check_fn in self._checks.items():
            start = time.monotonic()
            try:
                if asyncio.iscoroutinefunction(check_fn):
                    result = await check_fn()
                else:
                    result = check_fn()
                result.latency_ms = (time.monotonic() - start) * 1000
            except Exception as exc:
                result = HealthCheckResult(
                    name=name,
                    status=HealthStatus.UNHEALTHY,
                    message=str(exc),
                    latency_ms=(time.monotonic() - start) * 1000,
                )
            health.modules.append(result)

        health.compute_status()
        return health


# ── Graceful shutdown ─────────────────────────────────────────────────

class GracefulShutdown:
    """Handle graceful shutdown with timeout and cleanup."""

    def __init__(self, timeout: float = 30.0) -> None:
        self.timeout = timeout
        self._shutdown_event = asyncio.Event()
        self._cleanup_handlers: list[Any] = []

    def register_cleanup(self, handler: Any) -> None:
        """Register an async cleanup handler to run on shutdown."""
        self._cleanup_handlers.append(handler)

    def request_shutdown(self) -> None:
        """Signal that shutdown has been requested."""
        logger.info("Shutdown requested")
        self._shutdown_event.set()

    @property
    def is_shutting_down(self) -> bool:
        """Check if shutdown has been requested."""
        return self._shutdown_event.is_set()

    async def wait_for_shutdown(self) -> None:
        """Wait until shutdown is requested."""
        await self._shutdown_event.wait()

    async def execute_cleanup(self) -> None:
        """Run all cleanup handlers with timeout."""
        logger.info(f"Running {len(self._cleanup_handlers)} cleanup handlers (timeout={self.timeout}s)")

        for handler in self._cleanup_handlers:
            try:
                if asyncio.iscoroutinefunction(handler):
                    await asyncio.wait_for(handler(), timeout=self.timeout)
                else:
                    handler()
            except TimeoutError:
                logger.warning(f"Cleanup handler timed out: {handler}")
            except Exception as exc:
                logger.error(f"Cleanup handler failed: {handler} - {exc}")

        logger.info("Cleanup complete")

    def install_signal_handlers(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Install SIGTERM/SIGINT handlers for graceful shutdown."""
        try:
            loop = loop or asyncio.get_event_loop()
            for sig in (signal.SIGTERM, signal.SIGINT):
                loop.add_signal_handler(sig, self.request_shutdown)
        except (NotImplementedError, RuntimeError):
            # Windows doesn't support add_signal_handler
            # Python 3.10+ raises RuntimeError if no event loop exists
            logger.debug("Signal handlers not supported on this platform")


# ── Global instances ──────────────────────────────────────────────────

_health_checker = HealthChecker()
_graceful_shutdown = GracefulShutdown()


def get_health_checker() -> HealthChecker:
    """Get the global health checker instance."""
    return _health_checker


def get_graceful_shutdown() -> GracefulShutdown:
    """Get the global graceful shutdown instance."""
    return _graceful_shutdown
