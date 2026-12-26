# -*- coding: utf-8 -*-
"""Tenant-aware routing middleware and utilities."""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from .context import set_current_tenant_id, get_current_tenant_id

logger = logging.getLogger(__name__)

_TENANT_HEADER = "X-Tenant-ID"
_TENANT_PATH_PREFIX = "/api/v1"


class TenantMiddleware(BaseHTTPMiddleware):
    """Middleware that extracts tenant ID from request and sets it in context.

    Resolution order:
    1. X-Tenant-ID header (highest priority)
    2. URL path pattern: /api/v1/{tenant_slug}/...
    3. Default tenant ('default') for backward compatibility
    """

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        tenant_id = None

        # Priority 1: X-Tenant-ID header
        tenant_id = request.headers.get(_TENANT_HEADER)

        # Priority 2: URL path pattern /api/v1/{tenant_slug}/...
        if not tenant_id:
            tenant_id = self._extract_from_path(request.url.path)

        # Priority 3: Default tenant
        if not tenant_id:
            tenant_id = "default"

        # Normalize
        tenant_id = tenant_id.strip().lower().replace("-", "_")
        if not tenant_id.isidentifier():
            tenant_id = "default"

        set_current_tenant_id(tenant_id)
        request.state.tenant_id = tenant_id
        request.state.tenant_slug = tenant_id

        logger.debug(
            "TenantMiddleware: tenant_id=%s path=%s",
            tenant_id,
            request.url.path,
        )

        return await call_next(request)

    @staticmethod
    def _extract_from_path(path: str) -> Optional[str]:
        """Extract tenant slug from URL path like /api/v1/{slug}/agents/..."""
        parts = path.split("/")
        # Expected: /api/v1/{tenant_slug}/...
        if len(parts) >= 4 and parts[1] == "api" and parts[2] == "v1":
            candidate = parts[3]
            # Skip if it looks like a version or reserved path
            if candidate not in ("agents", "admin", "hub", "health", "auth", "version", "docs", "redoc", "openapi"):
                return candidate
        # Also support /api/agents/{agentId}/... pattern (legacy)
        # In this case, check for tenant in sub-path
        if len(parts) >= 4 and parts[1] == "api" and parts[2] == "agents":
            return None  # Fall through to default
        return None


def resolve_tenant_from_request(request: Request) -> str:
    """Resolve tenant ID from a request object.

    Checks headers, then path, then falls back to 'default'.
    """
    tenant_id = request.headers.get(_TENANT_HEADER)
    if not tenant_id:
        tenant_id = _TenantPathExtractor().extract(request.url.path)
    if not tenant_id:
        tenant_id = "default"
    return tenant_id.strip().lower().replace("-", "_")


class _TenantPathExtractor:
    """Utility to extract tenant from URL path."""

    RESERVED = {"agents", "admin", "hub", "health", "auth", "version", "docs", "redoc", "openapi"}

    def extract(self, path: str) -> Optional[str]:
        parts = path.split("/")
        if len(parts) >= 4 and parts[1] == "api" and parts[2] == "v1":
            candidate = parts[3]
            if candidate not in self.RESERVED:
                return candidate
        return None


def tenant_scoped_router_factory():
    """Create a router factory that prefixes all routes with /api/v1/{tenant_slug}/.

    Usage:
        tenant_router = tenant_scoped_router_factory()
        tenant_router.include_router(agents_router)
    """
    from fastapi import APIRouter
    router = APIRouter(prefix="/api/v1/{tenant_slug}", tags=["tenant-scoped"])
    return router