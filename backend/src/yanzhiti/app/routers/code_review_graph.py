# -*- coding: utf-8 -*-
"""CodeReview Graphs endpoints for the console frontend.

Mounted under ``/workspace/code-review-graph/``.  Operates on the active
coding project directory (same agent-context pattern as the git router).

Endpoints:
    POST /graph            — return the code graph as JSON (optionally focused
                             on a blast radius for the given changed files).
    POST /refine           — refine graph edges with the language server.
    POST /lsp-jump         — definition → callers closed loop for a location.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..agent_context import get_agent_for_request, get_coding_dir
from ...code_review_graph.graph_store import GraphStore
from ...code_review_graph.parser import parse_project
from ...code_review_graph.impact import analyze_impact
from ...code_review_graph.lsp_refine import refine_with_lsp, lsp_jump
from ...code_review_graph.visualize import graph_json

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/workspace/code-review-graph", tags=["code-review-graph"])


# ---------------------------------------------------------------------------
# Request models
# ---------------------------------------------------------------------------

class GraphRequest(BaseModel):
    changed_files: list[str] = Field(default_factory=list)
    max_nodes: int = 1500


class RefineRequest(BaseModel):
    files: list[str] = Field(default_factory=list)


class LspJumpRequest(BaseModel):
    file: str
    line: int
    character: int
    max_hops: int = 3


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _store_for(root: Path) -> GraphStore:
    return GraphStore.get_instance(root / ".yanzhiti_code_graph.db")


async def _resolve_root(request: Request) -> Path:
    ws = await get_agent_for_request(request)
    root = get_coding_dir(ws)
    if not root or not Path(root).is_dir():
        raise HTTPException(400, "coding project directory not resolved")
    return Path(root)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.post("/graph")
async def get_graph(body: GraphRequest, request: Request):
    """Return the code graph JSON (with optional blast-radius highlight)."""
    root = await _resolve_root(request)
    store = _store_for(root)
    # Ensure the graph exists; build if empty.
    g = store.load_full()
    if not g.symbols:
        parse_project(store, root)
    report = None
    if body.changed_files:
        report = analyze_impact(
            store, [str(root / f) for f in body.changed_files], root=root)
    return graph_json(store, report=report, max_nodes=body.max_nodes)


@router.post("/refine")
async def refine(body: RefineRequest, request: Request):
    """Refine graph edges with an available language server."""
    root = await _resolve_root(request)
    store = _store_for(root)
    symbol_ids = None
    if body.files:
        symbol_ids = [s.id for f in body.files
                      for s in store.symbols_in_file(str(root / f))]
    added = refine_with_lsp(store, root, symbol_ids=symbol_ids)
    return {"refined_edges_added": added}


@router.post("/lsp-jump")
async def lsp_jump_endpoint(body: LspJumpRequest, request: Request):
    """Definition → callers closed loop for a symbol location."""
    root = await _resolve_root(request)
    file = root / body.file
    if not file.exists():
        raise HTTPException(404, f"file not found: {body.file}")
    result = lsp_jump(root, file, body.line, body.character,
                      max_hops=body.max_hops)
    return result
