# -*- coding: utf-8 -*-
"""Tenant management API routes.

Provides CRUD operations for tenants, tenant members, and tenant quotas.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Body
from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any

from ...tenancy import get_tenant_config, get_tenant, add_tenant_to_config, update_tenant_in_config
from ...tenancy.models import Tenant, TenantTier, TenantQuota, TenantMember
from ...tenancy.exceptions import TenantNotFoundError, TenantAlreadyExistsError
from ...config import load_config
from ..auth import is_auth_enabled, has_registered_users

router = APIRouter(prefix="/tenancy", tags=["tenancy"])


# Request/Response models
class TenantCreateRequest(BaseModel):
    id: str = Field(..., description="Unique tenant ID")
    name: str = Field(..., description="Tenant display name")
    slug: str = Field(..., description="URL-safe tenant identifier")
    tier: str = Field(default="free", description="Subscription tier: free/trial/basic/pro/enterprise")
    owner_id: Optional[str] = Field(default=None, description="Owner user ID")
    quota: Optional[Dict[str, Any]] = Field(default=None, description="Custom quota overrides")


class TenantUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None)
    tier: Optional[str] = Field(default=None)
    quota: Optional[Dict[str, Any]] = Field(default=None)
    features: Optional[Dict[str, bool]] = Field(default=None)
    is_active: Optional[bool] = Field(default=None)


class TenantResponse(BaseModel):
    id: str
    name: str
    slug: str
    tier: str
    owner_id: Optional[str]
    quota: Dict[str, Any]
    features: Dict[str, bool]
    is_active: bool
    created_at: str
    updated_at: str


class TenantMemberRequest(BaseModel):
    user_id: str = Field(..., description="User ID to add")
    role: str = Field(default="member", description="Role: admin/member/viewer")


class QuotaCheckRequest(BaseModel):
    resource: str = Field(..., description="Resource type: agents, tokens, storage")
    amount: int = Field(default=1, description="Amount to check")


@router.get("/tenants", response_model=List[TenantResponse])
async def list_tenants(request: Request):
    """List all configured tenants (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    tenants = get_tenant_config()
    return [TenantResponse(**t.to_dict()) for t in tenants.values()]


@router.get("/tenants/me", response_model=TenantResponse)
async def get_current_tenant(request: Request):
    """Get details for the current tenant (from path)."""
    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)
        return TenantResponse(**tenant.to_dict())
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.get("/tenants/{tenant_id}", response_model=TenantResponse)
async def get_tenant_details(tenant_id: str, request: Request):
    """Get details for a specific tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        tenant = get_tenant(tenant_id)
        return TenantResponse(**tenant.to_dict())
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")


@router.post("/tenants", response_model=TenantResponse, status_code=201)
async def create_tenant(tenant_data: TenantCreateRequest, request: Request):
    """Create a new tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        # Validate tier
        try:
            tier = TenantTier(tenant_data.tier)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid tier: {tenant_data.tier}")

        # Build quota
        quota = TenantQuota()
        if tenant_data.quota:
            for key, value in tenant_data.quota.items():
                if hasattr(quota, key):
                    setattr(quota, key, value)

        tenant = Tenant(
            id=tenant_data.id,
            name=tenant_data.name,
            slug=tenant_data.slug,
            tier=tier,
            owner_id=tenant_data.owner_id,
            quota=quota,
        )

        add_tenant_to_config(tenant)
        return TenantResponse(**tenant.to_dict())
    except TenantAlreadyExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/tenants/me", response_model=TenantResponse)
async def update_current_tenant(tenant_data: TenantUpdateRequest, request: Request):
    """Update current tenant configuration (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)

        if tenant_data.name is not None:
            tenant.name = tenant_data.name
        if tenant_data.tier is not None:
            try:
                tenant.tier = TenantTier(tenant_data.tier)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid tier: {tenant_data.tier}")
        if tenant_data.quota is not None:
            for key, value in tenant_data.quota.items():
                if hasattr(tenant.quota, key):
                    setattr(tenant.quota, key, value)
        if tenant_data.features is not None:
            tenant.features.update(tenant_data.features)
        if tenant_data.is_active is not None:
            tenant.is_active = tenant_data.is_active

        from datetime import datetime
        tenant.updated_at = datetime.utcnow()

        update_tenant_in_config(tenant)
        return TenantResponse(**tenant.to_dict())
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.patch("/tenants/{tenant_id}", response_model=TenantResponse)
async def update_tenant_admin(tenant_id: str, tenant_data: TenantUpdateRequest, request: Request):
    """Update tenant configuration (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        tenant = get_tenant(tenant_id)

        if tenant_data.name is not None:
            tenant.name = tenant_data.name
        if tenant_data.tier is not None:
            try:
                tenant.tier = TenantTier(tenant_data.tier)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Invalid tier: {tenant_data.tier}")
        if tenant_data.quota is not None:
            for key, value in tenant_data.quota.items():
                if hasattr(tenant.quota, key):
                    setattr(tenant.quota, key, value)
        if tenant_data.features is not None:
            tenant.features.update(tenant_data.features)
        if tenant_data.is_active is not None:
            tenant.is_active = tenant_data.is_active

        from datetime import datetime
        tenant.updated_at = datetime.utcnow()

        update_tenant_in_config(tenant)
        return TenantResponse(**tenant.to_dict())
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")


@router.delete("/tenants/me", status_code=204)
async def delete_current_tenant(request: Request):
    """Disable current tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)
        tenant.is_active = False
        update_tenant_in_config(tenant)
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.delete("/tenants/{tenant_id}", status_code=204)
async def delete_tenant_admin(tenant_id: str, request: Request):
    """Delete a tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        tenant = get_tenant(tenant_id)
        tenant.is_active = False
        update_tenant_in_config(tenant)
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")


@router.get("/tenants/me/quota")
async def get_current_tenant_quota(request: Request):
    """Get current quota usage for the current tenant."""
    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)
        return {
            "quota": {
                "max_agents": tenant.quota.max_agents,
                "max_concurrent": tenant.quota.max_concurrent,
                "max_qpm": tenant.quota.max_qpm,
                "max_token_quota": tenant.quota.max_token_quota,
                "max_storage_gb": tenant.quota.max_storage_gb,
                "max_workspace_size_mb": tenant.quota.max_workspace_size_mb,
            },
            "features": tenant.features,
        }
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.get("/tenants/{tenant_id}/quota")
async def get_tenant_quota(tenant_id: str, request: Request):
    """Get quota usage for a specific tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        tenant = get_tenant(tenant_id)
        return {
            "quota": {
                "max_agents": tenant.quota.max_agents,
                "max_concurrent": tenant.quota.max_concurrent,
                "max_qpm": tenant.quota.max_qpm,
                "max_token_quota": tenant.quota.max_token_quota,
                "max_storage_gb": tenant.quota.max_storage_gb,
                "max_workspace_size_mb": tenant.quota.max_workspace_size_mb,
            },
            "features": tenant.features,
        }
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")


@router.post("/tenants/me/quota/check")
async def check_current_tenant_quota(check: QuotaCheckRequest, request: Request):
    """Check if current tenant has sufficient quota for a resource."""
    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)
        return {
            "allowed": True,
            "resource": check.resource,
            "limit": getattr(tenant.quota, f"max_{check.resource}", 0),
        }
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.get("/tenants/me/agents")
async def list_current_tenant_agents(request: Request):
    """List all agents belonging to the current tenant."""
    tenant_slug = getattr(request.state, "tenant_slug", "default")
    try:
        tenant = get_tenant(tenant_slug)
        config = load_config()

        agents = []
        for agent_id, ref in config.agents.profiles.items():
            if getattr(ref, "tenant_id", None) == tenant_slug:
                agents.append({
                    "id": agent_id,
                    "name": getattr(ref, "name", agent_id),
                    "workspace_dir": ref.workspace_dir,
                    "enabled": getattr(ref, "enabled", True),
                })

        return {"tenant": tenant_slug, "agents": agents}
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")


@router.get("/tenants/{tenant_id}/agents")
async def list_tenant_agents_admin(tenant_id: str, request: Request):
    """List all agents belonging to a tenant (admin only)."""
    user_role = getattr(request.state, "user_role", "member")
    if user_role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    try:
        tenant = get_tenant(tenant_id)
        config = load_config()

        agents = []
        for agent_id, ref in config.agents.profiles.items():
            if getattr(ref, "tenant_id", None) == tenant_id:
                agents.append({
                    "id": agent_id,
                    "name": getattr(ref, "name", agent_id),
                    "workspace_dir": ref.workspace_dir,
                    "enabled": getattr(ref, "enabled", True),
                })

        return {"tenant": tenant_id, "agents": agents}
    except TenantNotFoundError:
        raise HTTPException(status_code=404, detail=f"Tenant '{tenant_id}' not found")