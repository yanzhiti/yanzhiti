# -*- coding: utf-8 -*-
"""Global health check endpoint (QwenPaw v2.0.1 parity).

``GET /api/healthz`` aggregates the liveness of the core subsystems into one
machine-readable document so load balancers, orchestrators and monitoring
dashboards can probe the whole stack in a single round trip.

Unlike the per-subsystem endpoints (``/memos/health``, ``/anc/health``,
``/config/channels/{name}/health``) this endpoint never raises — each
component probe is wrapped and reported as ``ok`` / ``degraded`` / ``error``
so a single unhealthy subsystem does not take the endpoint down.
"""
from __future__ import annotations

import logging
import platform
import sys
import time
from typing import Any

from fastapi import APIRouter, Request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/healthz", tags=["healthz"])

_STARTED_AT = time.time()


def _safe(fn: Any, default: Any = None) -> Any:
    """Run a probe, swallowing exceptions into a degraded marker."""
    try:
        return fn()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("[healthz] probe failed: %s", exc)
        return default


@router.get("")
@router.get("/")
async def healthz(request: Request) -> dict[str, Any]:
    """Aggregate liveness of core subsystems."""
    state = request.app.state
    uptime = time.time() - _STARTED_AT

    components: dict[str, Any] = {}

    # ── Provider manager ──────────────────────────────────────────────
    provider_manager = getattr(state, "provider_manager", None)
    if provider_manager is not None:
        # NOTE: every field below is read through ``getattr``/``_safe``.
        # Reading ``p.id`` / ``active.model`` unguarded raised AttributeError
        # on partial provider objects, which propagated out of the endpoint
        # and turned /healthz into a 500 — even though this module promises
        # "never raises". A permanently-500 (or permanently-red) health probe
        # is also why the ``list_agents`` defect stayed invisible for 88 hits.
        providers: list = []
        try:
            info = provider_manager.list_provider_info()
            if hasattr(info, "__await__"):
                info = await info
            providers = [getattr(p, "id", str(p)) for p in (info or [])]
        except Exception as exc:
            logger.warning("[healthz] provider probe failed: %s", exc)
            providers = []
        active = _safe(lambda: provider_manager.get_active_model())
        active_model = None
        if active is not None:
            active_model = _safe(
                lambda: {
                    "provider_id": getattr(active, "provider_id", None),
                    "model_id": getattr(active, "model", None),
                }
            )
        components["provider_manager"] = {
            "status": "ok" if providers else "degraded",
            "providers": providers,
            "active_model": active_model,
        }
    else:
        components["provider_manager"] = {"status": "error", "detail": "not initialized"}

    # ── Local model manager ────────────────────────────────────────────
    local_models = getattr(state, "local_model_manager", None)
    if local_models is not None:
        downloaded = _safe(lambda: local_models.list_downloaded_models(), []) or []
        server = _safe(lambda: local_models.get_llamacpp_server_status(), {}) or {}
        components["local_models"] = {
            "status": "ok",
            "downloaded_models": len(downloaded),
            "server_running": bool(server.get("running")),
        }
    else:
        components["local_models"] = {"status": "error", "detail": "not initialized"}

    # ── Agent workspace registry (multi-agent manager) ────────────────
    registry = getattr(state, "workspace_registry", None)
    if registry is not None:
        # NOTE: ``WorkspaceRegistry`` (a ``MultiAgentManager`` subclass) has no
        # ``list_agents``; the real accessors are ``list_loaded_agents()`` and
        # ``list_agents_for_tenant(tenant_id)``. Calling ``list_agents()``
        # raised AttributeError on every probe, silently degrading /healthz.
        def _list_agents() -> list:
            for name in ("list_loaded_agents", "list_agents"):
                fn = getattr(registry, name, None)
                if callable(fn):
                    return list(fn())
            return []

        agents = _safe(_list_agents, []) or []
        components["agents"] = {
            "status": "ok",
            "agent_count": len(agents),
            "agents": [getattr(a, "id", str(a)) for a in agents],
        }
    else:
        components["agents"] = {"status": "degraded", "detail": "registry not available"}

    # ── Channel manager ────────────────────────────────────────────────
    channel_manager = getattr(state, "channel_manager", None)
    if channel_manager is not None:
        channels = _safe(lambda: getattr(channel_manager, "channels", []), []) or []
        components["channels"] = {
            "status": "ok",
            "channel_count": len(channels),
            "channels": [getattr(c, "channel", str(c)) for c in channels],
        }
    else:
        components["channels"] = {"status": "degraded", "detail": "channel manager not available"}

    # ── Overall ───────────────────────────────────────────────────────
    statuses = [
        c.get("status")
        for c in components.values()
        if isinstance(c, dict)
    ]
    overall = "ok"
    if "error" in statuses:
        overall = "error"
    elif "degraded" in statuses:
        overall = "degraded"

    return {
        "status": overall,
        "service": "yanzhiti",
        "version": str(_safe(lambda: __import__("yanzhiti").__version__, "unknown")),
        "uptime_seconds": round(uptime, 1),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "components": components,
    }


# ---------------------------------------------------------------------------
# /api/health compatibility alias (M7)
#
# 登记在 router 之外的独立 APIRouter，由 app routers/__init__.py 挂载（/api 前缀），
# 返回与 /api/healthz 完全一致的聚合语义；保持 /api/healthz 为主探活端点。
# ---------------------------------------------------------------------------
health_alias_router = APIRouter(tags=["health"])


@health_alias_router.get("/health")
async def health_alias(request: Request) -> dict[str, Any]:
    """兼容别名：与 ``GET /api/healthz`` 返回同一聚合健康文档。"""
    return await healthz(request)
