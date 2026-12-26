# -*- coding: utf-8 -*-
"""Tenant-aware configuration loading."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from ..config.utils import get_config_path
from .models import Tenant, TenantQuota, TenantTier
from .exceptions import TenantNotFoundError

logger = logging.getLogger(__name__)

_TENANTS_KEY = "tenants"
_DEFAULT_TENANT_ID = "default"


def _load_tenants_from_config() -> Dict[str, Tenant]:
    """Load all tenants from config.json under the 'tenants' key."""
    try:
        from ..config import load_config

        config = load_config()
    except Exception:
        logger.debug("Failed to load config for tenants", exc_info=True)
        return {}

    tenants_data = getattr(config, "tenants", None) or {}
    if isinstance(tenants_data, dict):
        tenants = {}
        for slug, data in tenants_data.items():
            tenant = _dict_to_tenant(slug, data)
            if tenant:
                tenants[slug] = tenant
        return tenants
    return {}


def _dict_to_tenant(slug: str, data: Dict[str, Any]) -> Optional[Tenant]:
    """Convert a dict from config to a Tenant object."""
    try:
        tier_str = data.get("tier", "free")
        tier = TenantTier(tier_str)
    except ValueError:
        tier = TenantTier.FREE

    quota_data = data.get("quota", {}) or {}
    quota = TenantQuota(
        max_agents=quota_data.get("max_agents", 3),
        max_concurrent=quota_data.get("max_concurrent", 5),
        max_qpm=quota_data.get("max_qpm", 60),
        max_token_quota=quota_data.get("max_token_quota", 1_000_000),
        max_storage_gb=quota_data.get("max_storage_gb", 10.0),
        max_workspace_size_mb=quota_data.get("max_workspace_size_mb", 500),
    )

    return Tenant(
        id=data.get("id", slug),
        name=data.get("name", slug),
        slug=slug,
        tier=tier,
        owner_id=data.get("owner_id"),
        quota=quota,
        metadata=data.get("metadata", {}),
        features=data.get("features", {}),
    )


def get_tenant_config() -> Dict[str, Tenant]:
    """Return all configured tenants.

    Always includes a 'default' tenant for backward compatibility.
    """
    tenants = _load_tenants_from_config()
    if _DEFAULT_TENANT_ID not in tenants:
        tenants[_DEFAULT_TENANT_ID] = Tenant(
            id=_DEFAULT_TENANT_ID,
            name="Default",
            slug=_DEFAULT_TENANT_ID,
            tier=TenantTier.FREE,
            quota=TenantQuota(),
        )
    return tenants


def get_tenant(tenant_id: str) -> Tenant:
    """Get a specific tenant by ID.

    Raises TenantNotFoundError if the tenant does not exist.
    """
    tenants = get_tenant_config()
    tenant = tenants.get(tenant_id)
    if tenant is None:
        raise TenantNotFoundError(tenant_id)
    return tenant


def get_default_tenant() -> Tenant:
    """Return the default tenant for backward compatibility."""
    return get_tenant(_DEFAULT_TENANT_ID)


def add_tenant_to_config(tenant: Tenant) -> None:
    """Add a new tenant to config.json."""
    config_path = get_config_path()
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}

    if "tenants" not in data:
        data["tenants"] = {}

    if tenant.slug in data["tenants"]:
        raise ValueError(f"Tenant '{tenant.slug}' already exists in config")

    data["tenants"][tenant.slug] = {
        "id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "tier": tenant.tier.value,
        "owner_id": tenant.owner_id,
        "quota": {
            "max_agents": tenant.quota.max_agents,
            "max_concurrent": tenant.quota.max_concurrent,
            "max_qpm": tenant.quota.max_qpm,
            "max_token_quota": tenant.quota.max_token_quota,
            "max_storage_gb": tenant.quota.max_storage_gb,
            "max_workspace_size_mb": tenant.quota.max_workspace_size_mb,
        },
        "features": tenant.features,
        "metadata": tenant.metadata,
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    logger.info("Added tenant '%s' to config", tenant.slug)


def update_tenant_in_config(tenant: Tenant) -> None:
    """Update an existing tenant in config.json."""
    config_path = get_config_path()
    with open(config_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "tenants" not in data or tenant.slug not in data["tenants"]:
        raise TenantNotFoundError(tenant.slug)

    data["tenants"][tenant.slug] = {
        "id": tenant.id,
        "name": tenant.name,
        "slug": tenant.slug,
        "tier": tenant.tier.value,
        "owner_id": tenant.owner_id,
        "quota": {
            "max_agents": tenant.quota.max_agents,
            "max_concurrent": tenant.quota.max_concurrent,
            "max_qpm": tenant.quota.max_qpm,
            "max_token_quota": tenant.quota.max_token_quota,
            "max_storage_gb": tenant.quota.max_storage_gb,
            "max_workspace_size_mb": tenant.quota.max_workspace_size_mb,
        },
        "features": tenant.features,
        "metadata": tenant.metadata,
    }

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

    logger.info("Updated tenant '%s' in config", tenant.slug)