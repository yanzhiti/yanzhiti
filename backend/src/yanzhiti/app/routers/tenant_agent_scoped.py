# -*- coding: utf-8 -*-
"""Tenant- and agent-scoped router that wraps existing routers under /api/v1/{tenant_slug}/agents/{agentId}/

This provides multi-tenant isolation by injecting tenant_id and agentId into request.state,
allowing downstream APIs to access the correct tenant and agent context.
"""

from fastapi import APIRouter, Request
from starlette.middleware.base import (
    BaseHTTPMiddleware,
    RequestResponseEndpoint,
)
from starlette.responses import Response

from ...tenancy.context import set_current_tenant_id, get_current_tenant_id
from ..agent_context import set_current_agent_id


class TenantAgentContextMiddleware(BaseHTTPMiddleware):
    """Middleware to inject tenant_id and agentId into request.state."""

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        """Extract tenant_id and agentId from path/headers."""
        import logging
        logger = logging.getLogger(__name__)

        tenant_id = None
        agent_id = None

        # Priority 1: Extract from URL path
        # Pattern: /api/v1/{tenant_slug}/agents/{agentId}/...
        path_parts = request.url.path.split("/")
        if len(path_parts) >= 6 and path_parts[1] == "api" and path_parts[2] == "v1":
            tenant_id = path_parts[3]
            if path_parts[4] == "agents":
                agent_id = path_parts[5]

        # Priority 2: Check headers
        if not tenant_id:
            tenant_id = request.headers.get("X-Tenant-ID")
        if not agent_id:
            agent_id = request.headers.get("X-Agent-Id")

        # Normalize
        if tenant_id:
            tenant_id = tenant_id.strip().lower().replace("-", "_")
            set_current_tenant_id(tenant_id)
            request.state.tenant_id = tenant_id
            request.state.tenant_slug = tenant_id
            logger.debug(f"TenantAgentContextMiddleware: tenant_id={tenant_id}")

        if agent_id:
            set_current_agent_id(agent_id)
            request.state.agent_id = agent_id
            logger.debug(f"TenantAgentContextMiddleware: agent_id={agent_id}")

        # Extract X-Root-Session-Id header for cross-session approval routing
        root_session_id = request.headers.get("X-Root-Session-Id")
        if root_session_id:
            # Inject into request.request_context for runner access
            if not hasattr(request, "request_context"):
                request.request_context = {}
            request.request_context["root_session_id"] = root_session_id
            logger.debug(
                "TenantAgentContextMiddleware: root_session_id=%s from "
                "X-Root-Session-Id header",
                root_session_id[:12],
            )

        response = await call_next(request)
        return response


def create_tenant_agent_scoped_router() -> APIRouter:
    """Create router that wraps all existing routers under /api/v1/{tenant_slug}/agents/{agentId}/

    Returns:
        APIRouter with all sub-routers mounted under /api/v1/{tenant_slug}/agents/{agentId}/
    """
    from .agent_status import router as agent_status_router
    from .skills import router as skills_router
    from .tools import router as tools_router
    from .config import router as config_router
    from .mcp import router as mcp_router
    from .mcp_oauth import router as mcp_oauth_router
    from .workspace import router as workspace_router
    from ..crons.api import router as cron_router
    from ..chats.api import router as chats_router
    from .console import router as console_router
    from .plugins import router as plugins_router

    router = APIRouter(prefix="/api/v1/{tenant_slug}/agents/{agentId}", tags=["tenant-agent-scoped"])

    # Include all agent-specific sub-routers (they keep their own prefixes)
    # /api/v1/{tenant_slug}/agents/{agentId}/agent-status -> agent_status_router
    # /api/v1/{tenant_slug}/agents/{agentId}/chats/* -> chats_router
    # /api/v1/{tenant_slug}/agents/{agentId}/config/* -> config_router (channels, heartbeat)
    # /api/v1/{tenant_slug}/agents/{agentId}/cron/* -> cron_router
    # /api/v1/{tenant_slug}/agents/{agentId}/mcp/* -> mcp_router
    # /api/v1/{tenant_slug}/agents/{agentId}/skills/* -> skills_router
    # /api/v1/{tenant_slug}/agents/{agentId}/tools/* -> tools_router
    # /api/v1/{tenant_slug}/agents/{agentId}/workspace/* -> workspace_router
    router.include_router(agent_status_router)
    router.include_router(chats_router)
    router.include_router(config_router)
    router.include_router(cron_router)
    router.include_router(mcp_oauth_router)
    router.include_router(mcp_router)
    router.include_router(skills_router)
    router.include_router(tools_router)
    router.include_router(workspace_router)
    router.include_router(console_router)
    router.include_router(plugins_router)

    return router


def create_tenant_scoped_router() -> APIRouter:
    """Create router for tenant-level operations (not agent-specific).

    Mounted at /api/v1/{tenant_slug}/
    """
    from .agents import router as agents_router
    from .config import router as config_router
    from .workspace import router as workspace_router
    from .tenancy import router as tenancy_router

    router = APIRouter(prefix="/api/v1/{tenant_slug}", tags=["tenant-scoped"])

    # Tenant-level routes
    router.include_router(agents_router)  # List/create agents for tenant
    router.include_router(config_router)  # Tenant-level config
    router.include_router(workspace_router)  # Tenant workspace management
    router.include_router(tenancy_router)  # Tenant management API

    return router