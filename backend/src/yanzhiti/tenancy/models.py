# -*- coding: utf-8 -*-
"""Tenant models for multi-tenant deployment."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional


class TenantTier(str, Enum):
    """Subscription tier for tenants."""

    FREE = "free"
    TRIAL = "trial"
    BASIC = "basic"
    PRO = "pro"
    ENTERPRISE = "enterprise"


@dataclass
class TenantQuota:
    """Resource quota limits for a tenant."""

    max_agents: int = 3
    max_concurrent: int = 5
    max_qpm: int = 60
    max_token_quota: int = 1_000_000
    max_storage_gb: float = 10.0
    max_workspace_size_mb: int = 500
    memory_isolation: bool = True
    custom_models: bool = False
    api_access: bool = True
    sso_enabled: bool = False

    def get_tier_defaults(self, tier: TenantTier) -> "TenantQuota":
        """Return quota defaults based on subscription tier."""
        defaults = {
            TenantTier.FREE: (
                2, 2, 30, 100_000, 5.0, 200
            ),
            TenantTier.TRIAL: (
                3, 5, 60, 500_000, 10.0, 500
            ),
            TenantTier.BASIC: (
                5, 10, 120, 2_000_000, 25.0, 1000
            ),
            TenantTier.PRO: (
                10, 20, 300, 10_000_000, 50.0, 5000
            ),
            TenantTier.ENTERPRISE: (
                50, 100, 0, 0, 500.0, 0
            ),
        }
        vals = defaults.get(tier, defaults[TenantTier.FREE])
        return TenantQuota(
            max_agents=vals[0],
            max_concurrent=vals[1],
            max_qpm=vals[2],
            max_token_quota=vals[3],
            max_storage_gb=vals[4],
            max_workspace_size_mb=vals[5],
        )


@dataclass
class Tenant:
    """Tenant (organization) model.

    A tenant is an isolated unit that owns one or more agent workspaces,
    users, and resources.
    """

    id: str
    name: str
    slug: str
    tier: TenantTier = TenantTier.FREE
    owner_id: Optional[str] = None
    quota: TenantQuota = field(default_factory=TenantQuota)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    is_active: bool = True
    features: Dict[str, bool] = field(default_factory=dict)

    def can_create_agent(self) -> bool:
        return self.quota.max_agents <= 0 or True  # runtime check against actual count

    def check_token_quota(self, tokens: int) -> bool:
        if self.tier == TenantTier.ENTERPRISE:
            return True
        return self.quota.max_token_quota <= 0 or tokens <= self.quota.max_token_quota

    def check_storage_quota(self, size_gb: float) -> bool:
        if self.tier == TenantTier.ENTERPRISE:
            return True
        return size_gb <= self.quota.max_storage_gb

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "slug": self.slug,
            "tier": self.tier.value,
            "owner_id": self.owner_id,
            "quota": {
                "max_agents": self.quota.max_agents,
                "max_concurrent": self.quota.max_concurrent,
                "max_qpm": self.quota.max_qpm,
                "max_token_quota": self.quota.max_token_quota,
                "max_storage_gb": self.quota.max_storage_gb,
                "max_workspace_size_mb": self.quota.max_workspace_size_mb,
            },
            "metadata": self.metadata,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "is_active": self.is_active,
            "features": self.features,
        }


@dataclass
class TenantMember:
    """A user's membership in a tenant."""

    tenant_id: str
    user_id: str
    role: str = "member"
    joined_at: datetime = field(default_factory=datetime.utcnow)
    is_active: bool = True

    @property
    def is_admin(self) -> bool:
        return self.role in ("admin", "owner")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "user_id": self.user_id,
            "role": self.role,
            "joined_at": self.joined_at.isoformat(),
            "is_active": self.is_active,
        }


@dataclass
class TenantSubscription:
    """Subscription record for a tenant."""

    tenant_id: str
    tier: TenantTier = TenantTier.FREE
    status: str = "active"
    start_at: Optional[datetime] = None
    end_at: Optional[datetime] = None
    token_used: int = 0
    token_quota: int = 0
    storage_used_gb: float = 0.0
    storage_quota_gb: float = 10.0

    def is_expired(self) -> bool:
        if self.tier == TenantTier.ENTERPRISE:
            return False
        if self.end_at is None:
            return False
        return datetime.utcnow() > self.end_at

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "tier": self.tier.value,
            "status": self.status,
            "start_at": self.start_at.isoformat() if self.start_at else None,
            "end_at": self.end_at.isoformat() if self.end_at else None,
            "token_used": self.token_used,
            "token_quota": self.token_quota,
            "storage_used_gb": self.storage_used_gb,
            "storage_quota_gb": self.storage_quota_gb,
            "is_expired": self.is_expired(),
        }