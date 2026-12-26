# -*- coding: utf-8 -*-
"""Skill Evolution API (MindMemOS Skill Evolution, local version).

Exposes the ``evolve`` / ``history`` / ``diff`` / ``rollback`` lifecycle for
workspace skills through REST endpoints. Backed by
``yanzhiti.agents.skill_system.evolution`` which keeps version snapshots next
to each skill's ``SKILL.md`` without touching the registry manifests.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field

from ..agent_context import get_agent_for_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills/evolution", tags=["skills-evolution"])


# ── Request models ──────────────────────────────────────────────────


class EvolveRequest(BaseModel):
    content: str = Field(..., description="New full SKILL.md content")
    note: str = Field("", description="What changed in this evolution")
    source: str = Field("experience", description="experience|user|rollback")


# ── Helpers ────────────────────────────────────────────────────────


async def _skill_dir(
    request: Request, agent_id: Optional[str], skill_name: str
) -> Path:
    workspace = await get_agent_for_request(request, agent_id)
    return Path(workspace.workspace_dir) / "skills" / skill_name


# ── Endpoints ──────────────────────────────────────────────────────


@router.get("/{skill_name}/history")
async def skill_history(
    request: Request,
    skill_name: str,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """List the evolution history of a skill."""
    from ...agents.skill_system import evolution

    skill_dir = await _skill_dir(request, agent_id, skill_name)
    if not (skill_dir / "SKILL.md").exists():
        raise HTTPException(status_code=404, detail=f"skill {skill_name} not found")
    return {"status": "ok", "skill": skill_name, "history": evolution.history(skill_dir)}


@router.post("/{skill_name}/evolve")
async def skill_evolve(
    request: Request,
    skill_name: str,
    req: EvolveRequest,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """Evolve a skill: snapshot current content and write new SKILL.md."""
    from ...agents.skill_system import evolution

    skill_dir = await _skill_dir(request, agent_id, skill_name)
    if not (skill_dir / "SKILL.md").exists():
        raise HTTPException(status_code=404, detail=f"skill {skill_name} not found")
    entry = evolution.evolve(
        skill_dir,
        req.content,
        note=req.note,
        source=req.source,
    )
    return {"status": "ok", "skill": skill_name, "entry": entry}


@router.get("/{skill_name}/diff")
async def skill_diff(
    request: Request,
    skill_name: str,
    v1: int,
    v2: int,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """Unified diff between two skill versions."""
    from ...agents.skill_system import evolution

    skill_dir = await _skill_dir(request, agent_id, skill_name)
    try:
        text = evolution.diff(skill_dir, v1, v2)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "ok", "skill": skill_name, "diff": text}


@router.post("/{skill_name}/rollback/{version}")
async def skill_rollback(
    request: Request,
    skill_name: str,
    version: int,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """Roll a skill back to a previous version."""
    from ...agents.skill_system import evolution

    skill_dir = await _skill_dir(request, agent_id, skill_name)
    try:
        entry = evolution.rollback(skill_dir, version)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "ok", "skill": skill_name, "entry": entry}
