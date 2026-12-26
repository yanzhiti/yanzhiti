# -*- coding: utf-8 -*-
"""Governance API endpoints.

Exposes the "max power mode" toggle so the frontend can let the user
choose between the default governance flow (sandbox + approval popups)
and a "maximum power" mode where ASK / SANDBOX_FALLBACK decisions are
auto-promoted to ALLOW. Hard DENY blocks (sudo, rm -rf /, …) are always
preserved regardless of this setting.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...governance.registry import (
    get_active_governor,
    iter_active_governors,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/governance", tags=["governance"])


class MaxPowerModeResponse(BaseModel):
    """Current max power mode status."""

    enabled: bool = Field(..., description="Whether max power mode is on")
    available: bool = Field(
        ...,
        description="False when no governor is running (setting is no-op)",
    )


class MaxPowerModeRequest(BaseModel):
    """Request body to toggle max power mode."""

    enabled: bool = Field(..., description="Turn max power mode on/off")


@router.get(
    "/max-power-mode",
    response_model=MaxPowerModeResponse,
    summary="Get current max power mode status",
)
async def get_max_power_mode() -> MaxPowerModeResponse:
    governor = get_active_governor()
    if governor is None:
        return MaxPowerModeResponse(enabled=False, available=False)
    return MaxPowerModeResponse(
        enabled=governor.get_max_power_mode(),
        available=True,
    )


@router.put(
    "/max-power-mode",
    response_model=MaxPowerModeResponse,
    summary="Toggle max power mode on/off",
)
async def set_max_power_mode(
    body: MaxPowerModeRequest,
) -> MaxPowerModeResponse:
    governors = iter_active_governors()
    if not governors:
        raise HTTPException(
            status_code=503,
            detail=(
                "Governance layer is not running. Start an agent session "
                "first so a governor is initialised."
            ),
        )
    for gov in governors:
        gov.set_max_power_mode(body.enabled)
    logger.info(
        "governance max-power-mode set to %s across %d governor(s)",
        body.enabled,
        len(governors),
    )
    return MaxPowerModeResponse(
        enabled=governors[0].get_max_power_mode(),
        available=True,
    )
