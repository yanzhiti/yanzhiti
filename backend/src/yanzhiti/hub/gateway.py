# -*- coding: utf-8 -*-
"""YanZhiTi Hub Gateway — Multi-tenant API Gateway and Reverse Proxy.

This module implements the Hub layer similar to QwenPaw Hub, providing:
- Tenant-aware request routing
- Reverse proxy for multi-tenant isolation
- Credential management
- Workspace access control
- Health checks and monitoring
"""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from yanzhiti.config import load_config
from yanzhiti.tenancy import get_tenant_config, get_tenant, Tenant
from yanzhiti.tenancy.context import set_current_tenant_id, get_current_tenant_id
from yanzhiti.tenancy.exceptions import TenantNotFoundError
from yanzhiti.app.workspace_registry import WorkspaceRegistry
from yanzhiti.app.auth import is_auth_enabled, verify_token

logger = logging.getLogger(__name__)


@dataclass
class HubConfig:
    """Configuration for the Hub gateway."""
    host: str = "0.0.0.0"
    port: int = 8665
    enable_reverse_proxy: bool = True
    proxy_timeout: float = 30.0
    max_request_size: int = 100 * 1024 * 1024  # 100MB
    rate_limit_per_tenant: int = 1000  # requests per minute
    enable_health_check: bool = True
    tenant_header: str = "X-Tenant-ID"


@dataclass
class TenantRoute:
    """Route configuration for a tenant."""
    tenant_id: str
    slug: str
    target_host: str = "localhost"
    target_port: int = 8665
    enabled: bool = True
    weight: int = 1
    health_check_path: str = "/api/health"


class HubGateway:
    """Main Hub gateway for multi-tenant request routing."""

    def __init__(
        self,
        config: Optional[HubConfig] = None,
        workspace_registry: Optional[WorkspaceRegistry] = None,
    ):
        self.config = config or HubConfig()
        self.workspace_registry = workspace_registry
        self.tenant_routes: Dict[str, TenantRoute] = {}
        self._app: Optional[FastAPI] = None
        self._request_counts: Dict[str, List[float]] = {}  # tenant_id -> [timestamps]

    def create_app(self) -> FastAPI:
        """Create the FastAPI application with Hub middleware."""
        @asynccontextmanager
        async def lifespan(app: FastAPI):
            await self._startup()
            yield
            await self._shutdown()

        app = FastAPI(
            title="YanZhiTi Hub Gateway",
            description="Multi-tenant API Gateway for YanZhiTi",
            version="1.0.0",
            lifespan=lifespan,
        )

        # Add CORS
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # Add Hub middleware
        app.middleware("http")(self._hub_middleware)

        # Register routes
        self._register_routes(app)

        self._app = app
        return app

    async def _startup(self):
        """Initialize Hub on startup."""
        logger.info("Starting YanZhiTi Hub Gateway")
        # Load tenant routes from config
        await self._load_tenant_routes()
        logger.info("Hub Gateway started successfully")

    async def _shutdown(self):
        """Cleanup on shutdown."""
        logger.info("Shutting down YanZhiTi Hub Gateway")

    async def _load_tenant_routes(self):
        """Load tenant routes from configuration."""
        try:
            tenants = get_tenant_config()
            for tenant in tenants.values():
                if tenant.is_active:
                    route = TenantRoute(
                        tenant_id=tenant.id,
                        slug=tenant.slug,
                        target_host="localhost",
                        target_port=self.config.port,
                    )
                    self.tenant_routes[tenant.slug] = route
                    logger.debug(f"Loaded route for tenant: {tenant.slug}")
        except Exception as e:
            logger.warning(f"Failed to load tenant routes: {e}")

    @asynccontextmanager
    async def _tenant_context(self, tenant_id: str):
        """Context manager for tenant-scoped operations."""
        old_tenant = get_current_tenant_id()
        set_current_tenant_id(tenant_id)
        try:
            yield
        finally:
            set_current_tenant_id(old_tenant)

    async def _hub_middleware(self, request: Request, call_next):
        """Main Hub middleware for tenant routing and rate limiting."""
        start_time = time.time()

        # Extract tenant ID
        tenant_id = self._extract_tenant_id(request)
        if not tenant_id:
            tenant_id = "default"

        # Rate limiting per tenant
        if not await self._check_rate_limit(tenant_id):
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded for tenant"},
                headers={"Retry-After": "60"},
            )

        # Set tenant context
        async with self._tenant_context(tenant_id):
            # Add tenant info to request state
            request.state.hub_tenant_id = tenant_id
            request.state.hub_start_time = start_time

            try:
                response = await call_next(request)
            except Exception as e:
                logger.error(f"Error processing request for tenant {tenant_id}: {e}")
                raise

        # Add Hub headers
        response.headers["X-Hub-Tenant"] = tenant_id
        response.headers["X-Hub-Processing-Time"] = f"{time.time() - start_time:.3f}"

        return response

    def _extract_tenant_id(self, request: Request) -> Optional[str]:
        """Extract tenant ID from request."""
        # 1. Check header
        tenant_id = request.headers.get(self.config.tenant_header)
        if tenant_id:
            return tenant_id.strip().lower().replace("-", "_")

        # 2. Check path: /api/v1/{tenant_slug}/...
        path_parts = request.url.path.split("/")
        if len(path_parts) >= 4 and path_parts[1] == "api" and path_parts[2] == "v1":
            candidate = path_parts[3]
            if candidate not in ("agents", "admin", "hub", "health", "auth", "version"):
                return candidate.strip().lower().replace("-", "_")

        # 3. Check query param
        tenant_id = request.query_params.get("tenant_id")
        if tenant_id:
            return tenant_id.strip().lower().replace("-", "_")

        return None

    async def _check_rate_limit(self, tenant_id: str) -> bool:
        """Check if tenant has exceeded rate limit."""
        now = time.time()
        minute_ago = now - 60

        if tenant_id not in self._request_counts:
            self._request_counts[tenant_id] = []

        # Clean old timestamps
        self._request_counts[tenant_id] = [
            ts for ts in self._request_counts[tenant_id] if ts > minute_ago
        ]

        if len(self._request_counts[tenant_id]) >= self.config.rate_limit_per_tenant:
            return False

        self._request_counts[tenant_id].append(now)
        return True

    def _register_routes(self, app: FastAPI):
        """Register Hub-specific routes."""

        @app.get("/hub/health", tags=["hub"])
        async def hub_health():
            """Hub health check endpoint."""
            return {
                "status": "healthy",
                "service": "yanzhiti-hub",
                "version": "1.0.0",
                "tenants_configured": len(self.tenant_routes),
            }

        @app.get("/hub/tenants", tags=["hub"])
        async def hub_list_tenants():
            """List all configured tenants."""
            tenants = get_tenant_config()
            return {
                "tenants": [
                    {
                        "id": t.id,
                        "slug": t.slug,
                        "name": t.name,
                        "tier": t.tier.value,
                        "is_active": t.is_active,
                    }
                    for t in tenants.values()
                ]
            }

        @app.get("/hub/tenants/{tenant_slug}/status", tags=["hub"])
        async def hub_tenant_status(tenant_slug: str):
            """Get status for a specific tenant."""
            try:
                tenant = get_tenant(tenant_slug)
                agents = []
                if self.workspace_registry:
                    agents = self.workspace_registry.list_agents_for_tenant(tenant.id)

                return {
                    "tenant": tenant.to_dict(),
                    "loaded_agents": agents,
                    "agent_count": len(agents),
                }
            except TenantNotFoundError:
                raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")

        @app.post("/hub/tenants/{tenant_slug}/agents/{agent_id}/reload", tags=["hub"])
        async def hub_reload_agent(tenant_slug: str, agent_id: str):
            """Reload a specific agent for a tenant (zero-downtime)."""
            try:
                tenant = get_tenant(tenant_slug)
                if self.workspace_registry:
                    success = await self.workspace_registry.reload_agent(
                        agent_id, tenant_id=tenant.id
                    )
                    return {"success": success, "agent_id": agent_id, "tenant": tenant_slug}
                raise HTTPException(status_code=503, detail="Workspace registry not available")
            except TenantNotFoundError:
                raise HTTPException(status_code=404, detail=f"Tenant '{tenant_slug}' not found")

        @app.get("/hub/metrics", tags=["hub"])
        async def hub_metrics():
            """Get Hub metrics."""
            return {
                "uptime_seconds": time.time() - getattr(self, "_start_time", time.time()),
                "tenant_routes": len(self.tenant_routes),
                "rate_limit_buckets": len(self._request_counts),
                "total_requests_last_minute": sum(
                    len(v) for v in self._request_counts.values()
                ),
            }

    def add_tenant_route(self, route: TenantRoute):
        """Add or update a tenant route."""
        self.tenant_routes[route.slug] = route

    def remove_tenant_route(self, slug: str):
        """Remove a tenant route."""
        self.tenant_routes.pop(slug, None)

    def get_tenant_route(self, slug: str) -> Optional[TenantRoute]:
        """Get tenant route by slug."""
        return self.tenant_routes.get(slug)


class CredentialManager:
    """Manages credentials for tenant workspaces."""

    def __init__(self):
        self._credentials: Dict[str, Dict[str, str]] = {}

    def set_credential(self, tenant_id: str, key: str, value: str):
        """Set a credential for a tenant."""
        if tenant_id not in self._credentials:
            self._credentials[tenant_id] = {}
        self._credentials[tenant_id][key] = value

    def get_credential(self, tenant_id: str, key: str) -> Optional[str]:
        """Get a credential for a tenant."""
        return self._credentials.get(tenant_id, {}).get(key)

    def get_all_credentials(self, tenant_id: str) -> Dict[str, str]:
        """Get all credentials for a tenant."""
        return self._credentials.get(tenant_id, {}).copy()

    def delete_credential(self, tenant_id: str, key: str):
        """Delete a credential for a tenant."""
        if tenant_id in self._credentials:
            self._credentials[tenant_id].pop(key, None)


class WorkspaceAccessControl:
    """Controls workspace access based on tenant and user roles."""

    def __init__(self):
        self._access_rules: Dict[str, Dict[str, List[str]]] = {}

    def grant_access(self, tenant_id: str, user_id: str, workspace_ids: List[str]):
        """Grant user access to specific workspaces in a tenant."""
        if tenant_id not in self._access_rules:
            self._access_rules[tenant_id] = {}
        self._access_rules[tenant_id][user_id] = workspace_ids

    def check_access(self, tenant_id: str, user_id: str, workspace_id: str) -> bool:
        """Check if user has access to a workspace."""
        rules = self._access_rules.get(tenant_id, {})
        allowed = rules.get(user_id, [])
        return workspace_id in allowed or "*" in allowed

    def revoke_access(self, tenant_id: str, user_id: str, workspace_id: str):
        """Revoke user access to a specific workspace."""
        if tenant_id in self._access_rules and user_id in self._access_rules[tenant_id]:
            allowed = self._access_rules[tenant_id][user_id]
            if workspace_id in allowed:
                allowed.remove(workspace_id)


# Global instances
_hub_gateway: Optional[HubGateway] = None
_credential_manager: Optional[CredentialManager] = None
_workspace_access: Optional[WorkspaceAccessControl] = None


def get_hub_gateway() -> HubGateway:
    """Get the global HubGateway instance."""
    global _hub_gateway
    if _hub_gateway is None:
        _hub_gateway = HubGateway()
    return _hub_gateway


def get_credential_manager() -> CredentialManager:
    """Get the global CredentialManager instance."""
    global _credential_manager
    if _credential_manager is None:
        _credential_manager = CredentialManager()
    return _credential_manager


def get_workspace_access_control() -> WorkspaceAccessControl:
    """Get the global WorkspaceAccessControl instance."""
    global _workspace_access
    if _workspace_access is None:
        _workspace_access = WorkspaceAccessControl()
    return _workspace_access


def create_hub_app(
    config: Optional[HubConfig] = None,
    workspace_registry: Optional[WorkspaceRegistry] = None,
) -> FastAPI:
    """Create a standalone Hub gateway FastAPI application."""
    gateway = HubGateway(config, workspace_registry)
    return gateway.create_app()