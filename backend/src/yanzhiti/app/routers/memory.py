# -*- coding: utf-8 -*-
"""Memory API – MindMemOS-style capabilities for the frontend.

Exposes the portable/shared memory pool, the feedback-correction loop, the
learned MindSchema index and the workspace file-system memory through REST
endpoints. All endpoints operate on the requesting agent's workspace memory
manager (which already carries the per-user ``shared_store``).
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException, Request
from pydantic import BaseModel, Field

from ..agent_context import get_agent_for_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/memory", tags=["memory"])


# ── Request models ──────────────────────────────────────────────────


class CorrectMemoryRequest(BaseModel):
    memory_id: str = Field(..., description="Target memory entry identifier")
    corrected_content: Optional[str] = Field(
        None, description="New full content replacing the memory"
    )
    feedback: Optional[str] = Field(
        None, description="Free-text correction note"
    )


class FeedbackRequest(BaseModel):
    query: str = Field(..., description="Query the feedback relates to")
    memory_id: Optional[str] = Field(None)
    rating: Optional[float] = Field(None)
    comment: Optional[str] = Field(None)


class SharedAddRequest(BaseModel):
    memory: str = Field(..., description="Memory text to share across agents")
    memory_type: str = Field("working", description="Memory type")


# ── Combined retrieval ──────────────────────────────────────────────


@router.get("/search")
async def search_memory(
    request: Request,
    agent_id: Optional[str] = None,
    query: str = "",
    top_k: int = 5,
    include_shared: bool = True,
    include_schema: bool = True,
    include_filesystem: bool = False,
) -> dict[str, Any]:
    """Fused retrieval across private + shared + schema + file-system memory."""
    if not query.strip():
        raise HTTPException(status_code=400, detail="query is required")
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    if mm is None:
        raise HTTPException(status_code=503, detail="memory manager unavailable")
    try:
        results = await mm.search_combined(
            query,
            top_k=top_k,
            include_shared=include_shared,
            include_schema=include_schema,
            include_filesystem=include_filesystem,
        )
    except Exception as exc:
        logger.warning("search_combined failed: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"status": "ok", "query": query, "results": results}


@router.get("/schema")
async def search_schema(
    request: Request,
    agent_id: Optional[str] = None,
    query: str = "",
    top_k: int = 3,
) -> dict[str, Any]:
    """Search the learned MindSchema patterns for this agent."""
    if not query.strip():
        raise HTTPException(status_code=400, detail="query is required")
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    if mm is None:
        raise HTTPException(status_code=503, detail="memory manager unavailable")
    return {"status": "ok", "query": query, "results": mm.search_schema(query, top_k)}


@router.get("/filesystem")
async def search_filesystem(
    request: Request,
    agent_id: Optional[str] = None,
    query: str = "",
    top_k: int = 5,
) -> dict[str, Any]:
    """Search the workspace file system."""
    if not query.strip():
        raise HTTPException(status_code=400, detail="query is required")
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    if mm is None:
        raise HTTPException(status_code=503, detail="memory manager unavailable")
    return {
        "status": "ok",
        "query": query,
        "results": mm.search_filesystem(query, top_k),
    }


# ── Feedback / correction loop ─────────────────────────────────────


@router.post("/correct")
async def correct_memory(
    request: Request,
    req: CorrectMemoryRequest,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """Correct or annotate an existing memory (MindMemOS feedback loop)."""
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    if mm is None:
        raise HTTPException(status_code=503, detail="memory manager unavailable")
    result = await mm.correct_memory(
        memory_id=req.memory_id,
        corrected_content=req.corrected_content,
        feedback=req.feedback,
    )
    return {"status": "ok", "result": result}


@router.post("/feedback")
async def feedback(
    request: Request,
    req: FeedbackRequest,
    agent_id: Optional[str] = None,
) -> dict[str, Any]:
    """Record explicit/implicit feedback about a retrieval or memory."""
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    if mm is None:
        raise HTTPException(status_code=503, detail="memory manager unavailable")
    result = await mm.feedback(
        query=req.query,
        memory_id=req.memory_id,
        rating=req.rating,
        comment=req.comment,
    )
    return {"status": "ok", "result": result}


# ── Shared (portable) memory pool ──────────────────────────────────


@router.get("/shared/search")
async def shared_search(
    request: Request,
    agent_id: Optional[str] = None,
    user_id: Optional[str] = None,
    query: str = "",
    top_k: int = 5,
) -> dict[str, Any]:
    """Search the user-level shared memory pool (portable across agents)."""
    if not query.strip():
        raise HTTPException(status_code=400, detail="query is required")
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    store = getattr(mm, "_shared_store", None) if mm else None
    if store is None:
        raise HTTPException(
            status_code=409,
            detail="shared memory disabled for this agent",
        )
    uid = user_id or getattr(mm, "user_id", None)
    results = store.search(query, user_id=uid, top_k=top_k)
    return {"status": "ok", "user_id": uid, "query": query, "results": results}


@router.post("/shared/add")
async def shared_add(
    request: Request,
    req: SharedAddRequest,
    agent_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> dict[str, Any]:
    """Add a memory to the user-level shared pool (explicit cross-agent share)."""
    workspace = await get_agent_for_request(request, agent_id)
    mm = getattr(workspace, "memory_manager", None)
    store = getattr(mm, "_shared_store", None) if mm else None
    if store is None:
        raise HTTPException(
            status_code=409,
            detail="shared memory disabled for this agent",
        )
    uid = user_id or getattr(mm, "user_id", None)
    result = store.add(req.memory, user_id=uid, memory_type=req.memory_type)
    return {"status": "ok", "user_id": uid, "result": result}


# ── 护城河补强之一: cross-customer industry flywheel ───────────────────


def _get_industry_schema():
    try:
        from ...agents.memory.industry_schema import (
            contribute_schema,
            get_industry_schema,
            list_industries,
            search_industry,
        )
        return contribute_schema, get_industry_schema, list_industries, search_industry
    except Exception:
        return (None, None, None, None)


def _get_industry_metrics():
    try:
        from ...agents.memory.industry_metrics import get_industry_metrics
        return get_industry_metrics
    except Exception:
        return None


class ContributeIndustryRequest(BaseModel):
    workspace: str = Field(..., description="Workspace id whose schema.md to ingest")
    industry: str = Field(..., description="Target industry key, e.g. legal/support")


@router.post("/industry/contribute")
async def contribute_industry(req: ContributeIndustryRequest) -> dict[str, Any]:
    """Ingest a workspace's de-identified schema into the industry flywheel."""
    contribute_schema, *_ = _get_industry_schema()
    if contribute_schema is None:
        raise HTTPException(status_code=501, detail="industry schema unavailable")
    added = contribute_schema(req.workspace, req.industry)
    return {"status": "ok", "industry": req.industry, "added": added}


# NOTE: static routes MUST be registered before the dynamic "/industry/{industry}"
# route below, otherwise FastAPI matches "/industry/metrics" as industry="metrics".
@router.get("/industry/list")
async def list_industry_schemas() -> dict[str, Any]:
    _, _, list_industries, _ = _get_industry_schema()
    if list_industries is None:
        return {"status": "ok", "industries": []}
    return {"status": "ok", "industries": list_industries()}


@router.get("/industry/metrics")
async def industry_metrics_endpoint() -> dict[str, Any]:
    """Flywheel effect metrics for frontend display."""
    get_metrics = _get_industry_metrics()
    if get_metrics is None:
        return {"status": "ok", "metrics": {}}
    return {"status": "ok", "metrics": get_metrics()}


@router.get("/industry/search")
async def search_industry_endpoint(industry: str, query: str = "") -> dict[str, Any]:
    """Search the aggregated industry library. industry/query are query params."""
    _, _, _, search_industry = _get_industry_schema()
    if search_industry is None or not industry or not query.strip():
        return {"status": "ok", "industry": industry, "results": []}
    return {
        "status": "ok",
        "industry": industry,
        "results": search_industry(industry, query),
    }


@router.get("/industry/{industry}")
async def get_industry_schema_endpoint(industry: str) -> dict[str, Any]:
    """Return the aggregated (de-identified) industry pattern markdown."""
    _, get_industry_schema, _, _ = _get_industry_schema()
    if get_industry_schema is None:
        return {"status": "ok", "industry": industry, "schema": ""}
    return {
        "status": "ok",
        "industry": industry,
        "schema": get_industry_schema(industry),
    }
