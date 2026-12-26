# -*- coding: utf-8 -*-
"""Global registry for active ResourceGovernor instances.

The governance layer creates one :class:`ResourceGovernor` per agent
session, but all governors for the same workspace share the same
``policy.yaml``. This registry lets the HTTP API layer reach the
in-memory governor instances so that toggling "max power mode" takes
effect immediately on every running agent — without a server restart.

References are stored weakly so that stopped governors are garbage
collected automatically.
"""

from __future__ import annotations

import weakref
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from .resource_governor import ResourceGovernor

_alive_governors: "weakref.WeakSet[ResourceGovernor]" = weakref.WeakSet()


def register_governor(governor: "ResourceGovernor") -> None:
    """Register a governor as active so the API layer can reach it."""
    _alive_governors.add(governor)


def unregister_governor(governor: "ResourceGovernor") -> None:
    """Remove a governor from the active set (called on shutdown)."""
    _alive_governors.discard(governor)


def get_active_governor() -> Optional["ResourceGovernor"]:
    """Return any one alive governor, or ``None`` if none registered.

    All governors for the same workspace share the same policy file, so
    reading from any one of them is sufficient for status queries.
    """
    for gov in _alive_governors:
        return gov
    return None


def iter_active_governors():
    """Iterate over all alive governors (for broadcasting updates)."""
    return list(_alive_governors)
