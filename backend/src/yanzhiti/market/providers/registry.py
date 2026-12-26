# -*- coding: utf-8 -*-
"""Provider registry for third-party market providers (护城河补强之三).

Allows external developers to register their own ``Provider`` instances into
the shared ``PROVIDERS`` dict, turning the market into a pluggable ecosystem
entry point rather than a closed internal catalog.
"""

from __future__ import annotations

from . import PROVIDERS
from .base import MarketProvider


def register_provider(name: str, provider: MarketProvider) -> None:
    """Register an external provider under ``name`` (overwrites if exists)."""
    PROVIDERS[name] = provider


def list_registered() -> list[str]:
    """Return names of all currently registered providers."""
    return sorted(PROVIDERS.keys())
