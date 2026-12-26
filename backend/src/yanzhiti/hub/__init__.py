# -*- coding: utf-8 -*-
"""YanZhiTi Hub — Multi-tenant API Gateway.

Provides:
- HubGateway: Main gateway for tenant-aware request routing
- CredentialManager: Tenant credential management
- WorkspaceAccessControl: Workspace access control
"""

from .gateway import (
    HubGateway,
    HubConfig,
    TenantRoute,
    CredentialManager,
    WorkspaceAccessControl,
    get_hub_gateway,
    get_credential_manager,
    get_workspace_access_control,
    create_hub_app,
)

__all__ = [
    "HubGateway",
    "HubConfig",
    "TenantRoute",
    "CredentialManager",
    "WorkspaceAccessControl",
    "get_hub_gateway",
    "get_credential_manager",
    "get_workspace_access_control",
    "create_hub_app",
]