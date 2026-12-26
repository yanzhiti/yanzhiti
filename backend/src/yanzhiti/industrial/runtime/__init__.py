# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Runtime Infrastructure for the Industrial AI Platform.

Provides the core runtime services:
- Module lifecycle management
- Health monitoring
- Resource management
- Graceful shutdown
"""

from src.yanzhiti.industrial.runtime.module import BaseModule, ModuleState
from src.yanzhiti.industrial.runtime.registry import ModuleRegistry, get_registry

__all__ = [
    "BaseModule",
    "ModuleState",
    "ModuleRegistry",
    "get_registry",
]
