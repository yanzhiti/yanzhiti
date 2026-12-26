# -*- coding: utf-8 -*-
"""Speed Mode API endpoints.

Provides endpoints for reading and toggling Speed Mode per agent.

Speed Mode trims the system prompt to a minimal set (identity, env-context,
language) so that local / small models experience much faster
time-to-first-token (TTFT).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..agent_context import get_agent_for_request
from ..utils import schedule_agent_reload

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/speed-mode", tags=["speed-mode"])


class SpeedModeToggleRequest(BaseModel):
    """Request body for toggling Speed Mode."""

    enabled: bool


@router.get(
    "",
    summary="Get Speed Mode state for the current agent",
)
async def get_speed_mode(request: Request) -> dict:
    """Return Speed Mode state from agent.json.

    Frontend calls this on agent switch / app boot so the UI toggle
    tracks the backend instead of stale browser cache.
    """
    import asyncio
    from ...config.config import load_agent_config

    workspace = await get_agent_for_request(request)
    loop = asyncio.get_running_loop()
    config = await loop.run_in_executor(
        None,
        load_agent_config,
        workspace.agent_id,
    )
    sm = config.speed_mode
    return {
        "enabled": bool(sm.enabled),
        "agent_id": config.id,
    }


@router.post(
    "",
    summary="Enable or disable Speed Mode for the current agent",
)
async def post_speed_mode_toggle(
    body: SpeedModeToggleRequest,
    request: Request,
) -> dict:
    """Toggle Speed Mode on or off.

    Persists the setting in ``agent.json`` under ``speed_mode.enabled``.
    When enabled, the next prompt build will only include essential
    contributors (identity, env-context, language), dramatically
    reducing system prompt size for faster TTFT on local models.

    Returns:
        Dict with ``enabled`` field reflecting the new state.
    """
    import asyncio
    from ...config.config import load_agent_config, save_agent_config

    workspace = await get_agent_for_request(request)

    loop = asyncio.get_running_loop()
    config = await loop.run_in_executor(
        None,
        load_agent_config,
        workspace.agent_id,
    )

    config.speed_mode.enabled = body.enabled

    await loop.run_in_executor(
        None,
        save_agent_config,
        config.id,
        config,
    )

    # Reload the agent so the new speed_mode.enabled value is picked up
    # by build_prompt() on the next request.
    schedule_agent_reload(request, config.id)

    logger.info(
        "Speed Mode %s for agent %s",
        "enabled" if body.enabled else "disabled",
        config.id,
    )
    return {
        "enabled": body.enabled,
        "agent_id": config.id,
    }