# -*- coding: utf-8 -*-
"""Tenant-aware storage path management."""

from pathlib import Path

from ..constant import WORKING_DIR
from .context import get_current_tenant_id


def get_tenant_working_dir(tenant_id: str = None) -> Path:
    """Return the working directory for a tenant.

    Args:
        tenant_id: Tenant identifier. If None, uses current context.

    Returns:
        Path to the tenant's working directory.
    """
    tid = tenant_id or get_current_tenant_id()
    return WORKING_DIR / "tenants" / tid


def get_tenant_workspace_dir(tenant_id: str = None, agent_id: str = None) -> Path:
    """Return the workspace directory for a tenant's agent.

    Args:
        tenant_id: Tenant identifier. If None, uses current context.
        agent_id: Agent identifier. If None, uses the active agent.

    Returns:
        Path to the tenant's agent workspace directory.
    """
    base = get_tenant_working_dir(tenant_id)
    if agent_id:
        return base / "workspaces" / agent_id
    return base / "workspaces"


def get_tenant_memory_dir(tenant_id: str = None, agent_id: str = None) -> Path:
    """Return the memory directory for a tenant's agent.

    Args:
        tenant_id: Tenant identifier. If None, uses current context.
        agent_id: Agent identifier. If None, returns the tenant memory root.

    Returns:
        Path to the tenant's memory directory.
    """
    base = get_tenant_working_dir(tenant_id) / "memory"
    if agent_id:
        return base / agent_id
    return base


def get_tenant_secrets_dir(tenant_id: str = None) -> Path:
    """Return the secrets directory for a tenant."""
    base = WORKING_DIR / "tenants" / (tenant_id or get_current_tenant_id())
    return base / "secret"


def get_tenant_backup_dir(tenant_id: str = None) -> Path:
    """Return the backup directory for a tenant."""
    base = WORKING_DIR / "tenants" / (tenant_id or get_current_tenant_id())
    return base / "backups"