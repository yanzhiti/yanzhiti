# -*- coding: utf-8 -*-
"""Workspace checkpoint API – snapshot / list / restore / delete.

Inspired by QwenPaw v2.1.0 "workspace checkpoints".  Mounted at
``/workspace/checkpoint``.  Uses :class:`WorkspaceCheckpoint` which writes
snapshots under ``<workspace_dir>/.checkpoints/``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field

from ..agent_context import get_agent_for_request
from ..workspace.checkpoint import WorkspaceCheckpoint

router = APIRouter(prefix="/workspace/checkpoint", tags=["workspace-checkpoint"])


class CreateRequest(BaseModel):
    label: str = Field(default="", description="Optional human label")


class RestoreRequest(BaseModel):
    checkpoint_id: str = Field(..., description="Checkpoint id to restore")


def _cp_for(request: Request) -> WorkspaceCheckpoint:
    agent = get_agent_for_request(request)
    if agent is None:
        raise HTTPException(status_code=404, detail="agent not found")
    workdir = getattr(agent, "workspace_dir", None)
    if not workdir or not Path(workdir).exists():
        # fall back to the agent id-based dir if needed
        aid = getattr(agent, "agent_id", "agent")
        workdir = os.path.join(os.path.expanduser("~"), ".yanzhiti", "workspaces", aid)
    return WorkspaceCheckpoint(workdir)


@router.get("")
def list_checkpoints(request: Request):
    """List checkpoints for the current workspace (newest first)."""
    cp = _cp_for(request)
    return {"checkpoints": cp.list()}


@router.post("")
def create_checkpoint(request: Request, body: CreateRequest = Body(default=CreateRequest())):
    """Create a new workspace checkpoint."""
    cp = _cp_for(request)
    meta = cp.create(label=body.label)
    return {"checkpoint": meta.to_dict()}


@router.get("/{checkpoint_id}")
def get_checkpoint(request: Request, checkpoint_id: str):
    cp = _cp_for(request)
    meta = cp.get(checkpoint_id)
    if meta is None:
        raise HTTPException(status_code=404, detail="checkpoint not found")
    return {"checkpoint": meta}


@router.post("/restore")
def restore_checkpoint(request: Request, body: RestoreRequest = Body(...)):
    """Restore the workspace to a checkpoint."""
    cp = _cp_for(request)
    ok = cp.restore(body.checkpoint_id)
    if not ok:
        raise HTTPException(status_code=404, detail="checkpoint not found")
    return {"restored": body.checkpoint_id}


@router.delete("/{checkpoint_id}")
def delete_checkpoint(request: Request, checkpoint_id: str):
    cp = _cp_for(request)
    removed = cp.delete(checkpoint_id)
    return {"deleted": checkpoint_id, "removed": removed}
