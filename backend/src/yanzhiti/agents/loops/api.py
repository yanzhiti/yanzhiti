# -*- coding: utf-8 -*-
"""HTTP API for the Loop Catalog (QwenPaw "Creator" / Loop Engineering).

Exposes the declarative loop catalog (built-ins + user YAML) so the console's
no-code loop editor can list, create, update and persist loops.  Reads/writes a
per-workspace (or global) ``loops.yaml`` via :class:`LoopCatalog`.

Routes are mounted under ``/loops``.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel, Field

from .catalog import LoopCatalog, LoopSpec

router = APIRouter(prefix="/loops", tags=["loops"])

# Global catalog file lives under the yanzhiti data dir; a per-workspace file
# can be layered later.  Keep it simple and global for now.
_LOOPS_YAML = os.path.join(
    os.path.expanduser("~"), ".yanzhiti", "loops.yaml"
)


def _catalog() -> LoopCatalog:
    cat = LoopCatalog()
    cat.load_yaml(_LOOPS_YAML)
    return cat


def _persist(cat: LoopCatalog) -> None:
    cat.to_yaml(_LOOPS_YAML)


class LoopSpecModel(BaseModel):
    name: str = Field(..., description="Loop id (unique)")
    template: str = Field(..., description="Template: UltraQA/Ralph/Ultrawork/Autopilot/Team")
    description: str = ""
    gate: Dict[str, Any] = Field(default_factory=dict)


@router.get("")
def list_loops() -> Dict[str, Any]:
    """List all catalogued loops (built-ins + user-defined)."""
    cat = _catalog()
    return {"loops": [cat.get(n).to_dict() for n in cat.names()]}


@router.get("/{name}")
def get_loop(name: str) -> Dict[str, Any]:
    cat = _catalog()
    spec = cat.get(name)
    if spec is None:
        raise HTTPException(status_code=404, detail="loop not found")
    return {"loop": spec.to_dict()}


@router.put("")
def upsert_loop(body: LoopSpecModel = Body(...)) -> Dict[str, Any]:
    """Create or update a loop definition."""
    cat = _catalog()
    try:
        spec = LoopSpec.from_dict(body.model_dump())
        cat.add(spec)
        _persist(cat)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid loop: {exc}")
    return {"loop": spec.to_dict()}


@router.delete("/{name}")
def delete_loop(name: str) -> Dict[str, Any]:
    cat = _catalog()
    removed = cat.remove(name)
    if not removed:
        raise HTTPException(status_code=404, detail="loop not found")
    _persist(cat)
    return {"deleted": name, "removed": True}
