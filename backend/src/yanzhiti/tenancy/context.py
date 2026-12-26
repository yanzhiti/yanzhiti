# -*- coding: utf-8 -*-
"""Tenant context variables for multi-tenant request tracking."""

from contextvars import ContextVar
from typing import Optional

from .models import Tenant

_current_tenant_id: ContextVar[Optional[str]] = ContextVar(
    "current_tenant_id",
    default=None,
)

_current_tenant: ContextVar[Optional[Tenant]] = ContextVar(
    "current_tenant",
    default=None,
)


def set_current_tenant_id(tenant_id: Optional[str]) -> None:
    """Set the current tenant ID in context."""
    _current_tenant_id.set(tenant_id)


def get_current_tenant_id() -> Optional[str]:
    """Get the current tenant ID from context.

    Returns the tenant_id from ContextVar, or falls back to
    the 'default' tenant for backward compatibility.
    """
    tenant_id = _current_tenant_id.get()
    if tenant_id:
        return tenant_id
    return "default"


def get_current_tenant() -> Optional[Tenant]:
    """Get the current Tenant object from context."""
    return _current_tenant.get()


def set_current_tenant(tenant: Optional[Tenant]) -> None:
    """Set the current Tenant object in context."""
    _current_tenant.set(tenant)


class TenantContext:
    """Context manager for setting tenant context for a block of code.

    Usage:
        async with TenantContext(tenant_id="acme"):
            # All operations here run under the 'acme' tenant
            workspace = await manager.get_agent("agent_1")
    """

    def __init__(self, tenant_id: Optional[str] = None, tenant: Optional[Tenant] = None):
        self.tenant_id = tenant_id
        self.tenant = tenant
        self._old_id: Optional[str] = None
        self._old_tenant: Optional[Tenant] = None

    async def __aenter__(self):
        self._old_id = _current_tenant_id.get()
        self._old_tenant = _current_tenant.get()
        if self.tenant_id is not None:
            _current_tenant_id.set(self.tenant_id)
        if self.tenant is not None:
            _current_tenant.set(self.tenant)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        _current_tenant_id.set(self._old_id)
        _current_tenant.set(self._old_tenant)
        return False

    def __enter__(self):
        return self.__aenter__()

    def __exit__(self, *args):
        self.__aexit__(*args)
        return False