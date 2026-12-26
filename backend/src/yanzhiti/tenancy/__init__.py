# -*- coding: utf-8 -*-
"""Tenant isolation layer for multi-tenant deployment.

Provides:
- Tenant models (Tenant, TenantMember, TenantSubscription)
- Tenant-aware configuration
- Tenant context (ContextVar-based)
- Tenant-aware routing utilities
- Tenant storage path management
"""

from .models import Tenant, TenantMember, TenantSubscription, TenantTier, TenantQuota
from .config import get_tenant_config, get_tenant, get_default_tenant, add_tenant_to_config, update_tenant_in_config
from ..config.config import TenantConfig, TenantQuotaConfig
from .context import (
    TenantContext,
    set_current_tenant_id,
    get_current_tenant_id,
    get_current_tenant,
)
from .exceptions import (
    TenantNotFoundError,
    TenantAlreadyExistsError,
    TenantInsufficientQuotaError,
    TenantAccessDeniedError,
)
from .storage import get_tenant_working_dir, get_tenant_workspace_dir, get_tenant_memory_dir

__all__ = [
    "Tenant",
    "TenantMember",
    "TenantSubscription",
    "TenantTier",
    "TenantQuota",
    "TenantConfig",
    "TenantQuotaConfig",
    "get_tenant_config",
    "get_tenant",
    "get_default_tenant",
    "add_tenant_to_config",
    "update_tenant_in_config",
    "TenantContext",
    "set_current_tenant_id",
    "get_current_tenant_id",
    "get_current_tenant",
    "TenantNotFoundError",
    "TenantAlreadyExistsError",
    "TenantInsufficientQuotaError",
    "TenantAccessDeniedError",
    "get_tenant_working_dir",
    "get_tenant_workspace_dir",
    "get_tenant_memory_dir",
]