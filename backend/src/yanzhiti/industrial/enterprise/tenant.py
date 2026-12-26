# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Multi-tenant management module for data isolation and resource quotas.

Provides soft isolation (namespace-based) and hard isolation (separate resources)
for enterprise multi-tenant deployments of industrial AI services.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class TenantIsolationLevel(StrEnum):
    """Tenant isolation strategy."""

    SOFT = "soft"  # Namespace-based logical isolation
    HARD = "hard"  # Separate resources (DB, cache, etc.)


class TenantState(StrEnum):
    """Tenant lifecycle state."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    TRIAL = "trial"
    TERMINATED = "terminated"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
class ResourceQuota(BaseModel):
    """Resource quota limits for a tenant."""

    # Compute
    max_cpu_cores: float = Field(default=4.0, description="Max CPU cores")
    max_memory_gb: float = Field(default=8.0, description="Max memory in GB")
    max_gpu_count: int = Field(default=0, description="Max GPU devices")

    # Storage
    max_storage_gb: float = Field(default=100.0, description="Max storage in GB")
    max_models: int = Field(default=10, description="Max registered models")
    max_datasets: int = Field(default=20, description="Max datasets")

    # API
    max_api_calls_per_day: int = Field(default=10000, description="Max API calls per day")
    max_concurrent_requests: int = Field(default=50, description="Max concurrent requests")

    # Features
    max_anomaly_models: int = Field(default=5, description="Max anomaly detection models")
    max_rag_collections: int = Field(default=3, description="Max RAG document collections")
    max_rag_documents: int = Field(default=1000, description="Max RAG documents per collection")
    max_edge_deployments: int = Field(default=5, description="Max edge deployment targets")

    # Safety
    max_sandbox_executions_per_hour: int = Field(default=100, description="Max sandbox runs per hour")


class TenantQuota(BaseModel):
    """Current quota usage tracking for a tenant."""

    # Current usage
    cpu_cores_used: float = 0.0
    memory_gb_used: float = 0.0
    gpu_count_used: int = 0
    storage_gb_used: float = 0.0
    models_count: int = 0
    datasets_count: int = 0

    # API usage (daily)
    api_calls_today: int = 0
    api_calls_date: str = Field(default_factory=lambda: datetime.now(UTC).strftime("%Y-%m-%d"))
    concurrent_requests: int = 0

    # Feature usage
    anomaly_models_count: int = 0
    rag_collections_count: int = 0
    rag_documents_count: int = 0
    edge_deployments_count: int = 0
    sandbox_executions_hour: int = 0
    sandbox_executions_hour_start: float = Field(default_factory=time.time)

    def check_api_daily_reset(self) -> None:
        """Reset daily API counter if the date has changed."""
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        if self.api_calls_date != today:
            self.api_calls_today = 0
            self.api_calls_date = today

    def check_sandbox_hourly_reset(self) -> None:
        """Reset hourly sandbox counter if the hour has changed."""
        now = time.time()
        if now - self.sandbox_executions_hour_start >= 3600:
            self.sandbox_executions_hour = 0
            self.sandbox_executions_hour_start = now


class Tenant(BaseModel):
    """Tenant entity with configuration and quota."""

    tenant_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    display_name: str = ""
    description: str = ""
    state: TenantState = TenantState.ACTIVE
    isolation_level: TenantIsolationLevel = TenantIsolationLevel.SOFT

    # Configuration
    config: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)

    # Quotas
    quota: ResourceQuota = Field(default_factory=ResourceQuota)
    usage: TenantQuota = Field(default_factory=TenantQuota)

    # Timestamps
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None

    # Contact
    admin_email: str = ""
    admin_name: str = ""

    # Namespace prefix for soft isolation
    @property
    def namespace(self) -> str:
        """Get the tenant's namespace prefix for soft isolation."""
        return f"tenant-{self.tenant_id[:8]}"

    def is_expired(self) -> bool:
        """Check if the tenant has expired."""
        if self.expires_at is None:
            return False
        return datetime.now(UTC) > self.expires_at

    def is_active(self) -> bool:
        """Check if the tenant is active and usable."""
        return self.state == TenantState.ACTIVE and not self.is_expired()


# ---------------------------------------------------------------------------
# Quota Check Result
# ---------------------------------------------------------------------------
class QuotaCheckResult(BaseModel):
    """Result of a quota check."""

    allowed: bool
    resource: str
    current: float
    limit: float
    message: str = ""


# ---------------------------------------------------------------------------
# TenantManager
# ---------------------------------------------------------------------------
class TenantManager:
    """Multi-tenant management with isolation and quota enforcement.

    Supports soft isolation (namespace-based) and hard isolation (separate
    resources) for enterprise deployments.

    Usage::

        tm = TenantManager()
        tenant = tm.create_tenant("acme-corp", display_name="Acme Corporation")
        # Check quota before operation
        check = tm.check_quota(tenant.tenant_id, "max_models")
        if check.allowed:
            # Proceed with operation
            tm.increment_usage(tenant.tenant_id, "models_count")
    """

    def __init__(
        self,
        default_quota: ResourceQuota | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self._tenants: dict[str, Tenant] = {}
        self._default_quota = default_quota or ResourceQuota()
        self._event_bus = event_bus or get_event_bus()

    # ------------------------------------------------------------------
    # Tenant CRUD
    # ------------------------------------------------------------------
    def create_tenant(
        self,
        name: str,
        *,
        display_name: str = "",
        description: str = "",
        isolation_level: TenantIsolationLevel = TenantIsolationLevel.SOFT,
        quota: ResourceQuota | None = None,
        admin_email: str = "",
        admin_name: str = "",
        expires_at: datetime | None = None,
    ) -> Tenant:
        """Create a new tenant.

        Args:
            name: Unique tenant name (slug-like).
            display_name: Human-readable name.
            description: Tenant description.
            isolation_level: Soft or hard isolation.
            quota: Custom quota (uses default if not provided).
            admin_email: Admin contact email.
            admin_name: Admin contact name.
            expires_at: Optional expiration time.

        Returns:
            The newly created Tenant.

        Raises:
            ValueError: If tenant name already exists.
        """
        # Check uniqueness
        for existing in self._tenants.values():
            if existing.name == name:
                raise ValueError(f"Tenant '{name}' already exists")

        tenant = Tenant(
            name=name,
            display_name=display_name or name,
            description=description,
            isolation_level=isolation_level,
            quota=quota or self._default_quota.model_copy(),
            admin_email=admin_email,
            admin_name=admin_name,
            expires_at=expires_at,
        )
        self._tenants[tenant.tenant_id] = tenant

        self._event_bus.publish_sync(
            Event(
                event_type="enterprise.tenant_created",
                payload={
                    "tenant_id": tenant.tenant_id,
                    "name": name,
                    "isolation_level": isolation_level.value,
                },
            ),
        )

        return tenant

    def get_tenant(self, tenant_id: str) -> Tenant | None:
        """Get a tenant by ID."""
        return self._tenants.get(tenant_id)

    def get_tenant_by_name(self, name: str) -> Tenant | None:
        """Get a tenant by name."""
        for tenant in self._tenants.values():
            if tenant.name == name:
                return tenant
        return None

    def update_tenant(self, tenant_id: str, **updates: Any) -> Tenant | None:
        """Update tenant fields.

        Args:
            tenant_id: Tenant ID to update.
            **updates: Fields to update (display_name, description, state, quota, etc.)

        Returns:
            Updated Tenant, or None if not found.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return None

        allowed_fields = {
            "display_name", "description", "state", "isolation_level",
            "admin_email", "admin_name", "expires_at", "config", "metadata",
        }
        for key, value in updates.items():
            if key in allowed_fields:
                setattr(tenant, key, value)
            elif key == "quota" and isinstance(value, ResourceQuota):
                tenant.quota = value

        tenant.updated_at = datetime.now(UTC)

        self._event_bus.publish_sync(
            Event(
                event_type="enterprise.tenant_updated",
                payload={
                    "tenant_id": tenant_id,
                    "updates": {k: str(v) for k, v in updates.items()},
                },
            ),
        )
        return tenant

    def delete_tenant(self, tenant_id: str) -> bool:
        """Delete a tenant.

        Returns:
            True if tenant was deleted, False if not found.
        """
        if tenant_id in self._tenants:
            del self._tenants[tenant_id]
            self._event_bus.publish_sync(
                Event(
                    event_type="enterprise.tenant_deleted",
                    payload={"tenant_id": tenant_id},
                )
            )
            return True
        return False

    def list_tenants(
        self,
        state: TenantState | None = None,
        isolation_level: TenantIsolationLevel | None = None,
    ) -> list[Tenant]:
        """List tenants with optional filters."""
        tenants = list(self._tenants.values())
        if state:
            tenants = [t for t in tenants if t.state == state]
        if isolation_level:
            tenants = [t for t in tenants if t.isolation_level == isolation_level]
        return tenants

    # ------------------------------------------------------------------
    # Quota management
    # ------------------------------------------------------------------
    def check_quota(self, tenant_id: str, resource: str, increment: float = 1.0) -> QuotaCheckResult:
        """Check if a tenant can use more of a resource.

        Args:
            tenant_id: Tenant ID.
            resource: Resource name (e.g., "max_models", "max_api_calls_per_day").
            increment: Amount to check against.

        Returns:
            QuotaCheckResult with allowed status and details.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return QuotaCheckResult(
                allowed=False,
                resource=resource,
                current=0,
                limit=0,
                message=f"Tenant '{tenant_id}' not found",
            )

        if not tenant.is_active():
            return QuotaCheckResult(
                allowed=False,
                resource=resource,
                current=0,
                limit=0,
                message=f"Tenant '{tenant.name}' is not active (state: {tenant.state.value})",
            )

        # Reset daily/hourly counters
        tenant.usage.check_api_daily_reset()
        tenant.usage.check_sandbox_hourly_reset()

        # Map resource name to (current_field, limit_field)
        quota_map: dict[str, tuple[str, str]] = {
            "max_cpu_cores": ("cpu_cores_used", "max_cpu_cores"),
            "max_memory_gb": ("memory_gb_used", "max_memory_gb"),
            "max_gpu_count": ("gpu_count_used", "max_gpu_count"),
            "max_storage_gb": ("storage_gb_used", "max_storage_gb"),
            "max_models": ("models_count", "max_models"),
            "max_datasets": ("datasets_count", "max_datasets"),
            "max_api_calls_per_day": ("api_calls_today", "max_api_calls_per_day"),
            "max_concurrent_requests": ("concurrent_requests", "max_concurrent_requests"),
            "max_anomaly_models": ("anomaly_models_count", "max_anomaly_models"),
            "max_rag_collections": ("rag_collections_count", "max_rag_collections"),
            "max_rag_documents": ("rag_documents_count", "max_rag_documents"),
            "max_edge_deployments": ("edge_deployments_count", "max_edge_deployments"),
            "max_sandbox_executions_per_hour": ("sandbox_executions_hour", "max_sandbox_executions_per_hour"),
        }

        if resource not in quota_map:
            return QuotaCheckResult(
                allowed=False,
                resource=resource,
                current=0,
                limit=0,
                message=f"Unknown resource: {resource}",
            )

        usage_attr, limit_attr = quota_map[resource]
        current = getattr(tenant.usage, usage_attr)
        limit = getattr(tenant.quota, limit_attr)

        if current + increment > limit:
            return QuotaCheckResult(
                allowed=False,
                resource=resource,
                current=current,
                limit=limit,
                message=f"Quota exceeded for {resource}: {current + increment}/{limit}",
            )

        return QuotaCheckResult(
            allowed=True,
            resource=resource,
            current=current,
            limit=limit,
            message=f"Quota OK for {resource}: {current + increment}/{limit}",
        )

    def increment_usage(self, tenant_id: str, resource: str, amount: float = 1.0) -> bool:
        """Increment a tenant's resource usage.

        Args:
            tenant_id: Tenant ID.
            resource: Usage field name (e.g., "models_count", "api_calls_today").
            amount: Amount to increment.

        Returns:
            True if usage was updated, False if tenant not found.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return False

        # Reset counters as needed
        tenant.usage.check_api_daily_reset()
        tenant.usage.check_sandbox_hourly_reset()

        current = getattr(tenant.usage, resource, None)
        if current is not None and isinstance(current, (int, float)):
            setattr(tenant.usage, resource, current + amount)
            return True

        return False

    def decrement_usage(self, tenant_id: str, resource: str, amount: float = 1.0) -> bool:
        """Decrement a tenant's resource usage."""
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return False

        current = getattr(tenant.usage, resource, None)
        if current is not None and isinstance(current, (int, float)):
            setattr(tenant.usage, resource, max(0, current - amount))
            return True

        return False

    # ------------------------------------------------------------------
    # Tenant isolation helpers
    # ------------------------------------------------------------------
    def get_resource_key(self, tenant_id: str, resource_type: str, resource_id: str) -> str:
        """Get a tenant-namespaced resource key for soft isolation.

        Args:
            tenant_id: Tenant ID.
            resource_type: Resource type (e.g., "model", "dataset", "collection").
            resource_id: Resource identifier.

        Returns:
            Namespaced key like "tenant-abc12345:model:resource_id"
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            raise ValueError(f"Tenant '{tenant_id}' not found")

        if tenant.isolation_level == TenantIsolationLevel.HARD:
            # Hard isolation: use separate prefix
            return f"isolated-{tenant.tenant_id[:8]}:{resource_type}:{resource_id}"
        else:
            # Soft isolation: namespace prefix
            return f"{tenant.namespace}:{resource_type}:{resource_id}"

    def get_tenant_config(self, tenant_id: str, key: str, default: Any = None) -> Any:
        """Get a tenant-specific configuration value.

        Args:
            tenant_id: Tenant ID.
            key: Configuration key.
            default: Default value if key not found.

        Returns:
            Configuration value, or default.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return default
        return tenant.config.get(key, default)

    def set_tenant_config(self, tenant_id: str, key: str, value: Any) -> bool:
        """Set a tenant-specific configuration value.

        Returns:
            True if set, False if tenant not found.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return False
        tenant.config[key] = value
        tenant.updated_at = datetime.now(UTC)
        return True

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------
    def get_tenant_stats(self, tenant_id: str) -> dict[str, Any] | None:
        """Get usage statistics for a tenant.

        Returns:
            Dictionary with quota and usage info, or None if not found.
        """
        tenant = self._tenants.get(tenant_id)
        if tenant is None:
            return None

        tenant.usage.check_api_daily_reset()
        tenant.usage.check_sandbox_hourly_reset()

        return {
            "tenant_id": tenant.tenant_id,
            "name": tenant.name,
            "state": tenant.state.value,
            "isolation_level": tenant.isolation_level.value,
            "quota": tenant.quota.model_dump(),
            "usage": tenant.usage.model_dump(),
            "is_active": tenant.is_active(),
            "is_expired": tenant.is_expired(),
        }

    def get_global_stats(self) -> dict[str, Any]:
        """Get global tenant statistics."""
        tenants = list(self._tenants.values())
        return {
            "total_tenants": len(tenants),
            "active_tenants": sum(1 for t in tenants if t.is_active()),
            "suspended_tenants": sum(1 for t in tenants if t.state == TenantState.SUSPENDED),
            "trial_tenants": sum(1 for t in tenants if t.state == TenantState.TRIAL),
            "hard_isolation": sum(1 for t in tenants if t.isolation_level == TenantIsolationLevel.HARD),
            "soft_isolation": sum(1 for t in tenants if t.isolation_level == TenantIsolationLevel.SOFT),
        }
