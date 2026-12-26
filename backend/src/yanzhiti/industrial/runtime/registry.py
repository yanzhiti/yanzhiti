# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Module registry for managing all industrial AI modules.

Provides centralized registration, discovery, and lifecycle
management of all platform modules.
"""

from __future__ import annotations

from loguru import logger

from src.yanzhiti.industrial.runtime.module import BaseModule, HealthStatus, ModuleState


class ModuleRegistry:
    """Central registry for all industrial AI modules.

    Manages:
    - Module registration and discovery
    - Coordinated lifecycle (initialize/start/stop all)
    - Health aggregation
    - Metrics collection
    """

    def __init__(self) -> None:
        self._modules: dict[str, BaseModule] = {}
        self._initialized = False

    def register(self, module: BaseModule) -> None:
        """Register a module with the registry."""
        if module.name in self._modules:
            logger.warning(f"Module {module.name} already registered, replacing")
        self._modules[module.name] = module
        logger.info(f"Registered module: {module.name}")

    def unregister(self, name: str) -> None:
        """Unregister a module by name."""
        if name in self._modules:
            del self._modules[name]
            logger.info(f"Unregistered module: {name}")

    def get(self, name: str) -> BaseModule | None:
        """Get a module by name."""
        return self._modules.get(name)

    def list_modules(self) -> list[str]:
        """List all registered module names."""
        return list(self._modules.keys())

    def get_module(self, name: str) -> BaseModule:
        """Get a module by name, raising KeyError if not found."""
        if name not in self._modules:
            raise KeyError(f"Module '{name}' not registered. Available: {self.list_modules()}")
        return self._modules[name]

    async def initialize_all(self) -> None:
        """Initialize all registered modules."""
        if self._initialized:
            logger.warning("Modules already initialized")
            return

        logger.info(f"Initializing {len(self._modules)} modules...")
        for name, module in self._modules.items():
            try:
                await module.initialize()
                logger.info(f"Module {name} initialized")
            except Exception as e:
                logger.error(f"Failed to initialize module {name}: {e}")
                # Continue with other modules

        self._initialized = True
        logger.info("All modules initialized")

    async def start_all(self) -> None:
        """Start all registered modules."""
        logger.info(f"Starting {len(self._modules)} modules...")
        for name, module in self._modules.items():
            try:
                await module.start()
                logger.info(f"Module {name} started")
            except Exception as e:
                logger.error(f"Failed to start module {name}: {e}")

        logger.info("All modules started")

    async def stop_all(self) -> None:
        """Stop all registered modules in reverse order."""
        logger.info(f"Stopping {len(self._modules)} modules...")
        for name in reversed(list(self._modules.keys())):
            module = self._modules[name]
            try:
                await module.stop()
                logger.info(f"Module {name} stopped")
            except Exception as e:
                logger.error(f"Error stopping module {name}: {e}")

        self._initialized = False
        logger.info("All modules stopped")

    async def health_check_all(self) -> dict[str, HealthStatus]:
        """Run health checks on all modules."""
        results = {}
        for name, module in self._modules.items():
            results[name] = await module.health_check()
        return results

    def get_all_metrics(self) -> dict[str, dict]:
        """Get metrics from all modules."""
        return {name: module.get_metrics() for name, module in self._modules.items()}

    def get_modules_by_state(self, state: ModuleState) -> list[BaseModule]:
        """Get all modules in a specific state."""
        return [m for m in self._modules.values() if m.state == state]

    @property
    def is_healthy(self) -> bool:
        """Check if all modules are healthy."""
        return all(
            m.state in (ModuleState.READY, ModuleState.RUNNING)
            for m in self._modules.values()
        )


# Global registry singleton
_registry: ModuleRegistry | None = None


def get_registry() -> ModuleRegistry:
    """Get the global module registry."""
    global _registry
    if _registry is None:
        _registry = ModuleRegistry()
    return _registry


def reset_registry() -> None:
    """Reset the global registry (for testing)."""
    global _registry
    _registry = None
