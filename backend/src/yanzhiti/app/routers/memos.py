# -*- coding: utf-8 -*-
"""MemOS (memo_local) API routes for frontend interaction.

Provides endpoints that proxy requests to the memo_local gateway,
allowing the YANZHITI03 frontend to manage corpus, training, and
memory versions through a unified API surface.

All endpoints are mounted under ``/api/memos``.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, UploadFile, File
from pydantic import BaseModel

from ...memos import get_memos_client

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/memos", tags=["memos"])


# ── Request models ──────────────────────────────────────────────────


class ProcessCorpusRequest(BaseModel):
    """Request body for triggering corpus processing."""

    enable_merge: bool = False
    enable_entity: bool = False
    enable_cross: bool = False


class TrainMemoryRequest(BaseModel):
    """Request body for starting a training task."""

    corpus_id: str
    memory_id: Optional[str] = None


class SwitchMemoryRequest(BaseModel):
    """Request body for switching active memory version."""

    memory_id: str


class MergeMemoriesRequest(BaseModel):
    """Request body for TIES merging memory versions."""

    version_ids: list[str]
    new_memory_id: Optional[str] = None
    description: Optional[str] = None


# ── Helper ──────────────────────────────────────────────────────────


def _graceful(result: dict[str, Any]) -> dict[str, Any]:
    """Return result or disabled response if MemOS is unreachable."""
    if result.get("status") == "unreachable" or result.get("error"):
        return {
            "status": "disabled",
            "available": False,
            "message": "MemOS service is not running.",
        }
    return result


# ── System monitoring ───────────────────────────────────────────────


@router.get("/health")
async def health_check() -> dict[str, Any]:
    """Check MemOS gateway and backend connectivity."""
    client = get_memos_client()
    result = await client.health_check()
    if result.get("status") == "unreachable" or result.get("error"):
        return {
            "status": "disabled",
            "available": False,
            "message": "MemOS service is not running. Start it to enable persistent memory.",
        }
    return result


@router.get("/stats")
async def get_stats() -> dict[str, Any]:
    """Get MemOS runtime statistics."""
    client = get_memos_client()
    result = await client.get_stats()
    if result.get("status") == "unreachable" or result.get("error"):
        return {
            "status": "disabled",
            "available": False,
            "stats": {},
            "message": "MemOS service is not running.",
        }
    return result


@router.get("/logs")
async def get_logs(limit: int = 50) -> dict[str, Any]:
    """Get recent MemOS log entries."""
    client = get_memos_client()
    result = await client.get_logs(limit=limit)
    return _graceful(result)


@router.get("/models")
async def list_models() -> dict[str, Any]:
    """List available MemOS models."""
    client = get_memos_client()
    result = await client.list_models()
    return _graceful(result)


# ── Corpus management ───────────────────────────────────────────────


@router.post("/corpus/upload")
async def upload_corpus(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload a document (DOCX/PDF/TXT/MD) to MemOS."""
    client = get_memos_client()
    content = await file.read()
    # Use httpx files format
    result = await client._request(
        "POST",
        "/api/v1/corpus/upload",
        files={"file": (file.filename or "upload", content)},
    )
    return _graceful(result)


@router.get("/corpus/list")
async def list_corpus() -> dict[str, Any]:
    """List all uploaded corpus."""
    client = get_memos_client()
    result = await client.list_corpus()
    return _graceful(result)


@router.get("/corpus/{corpus_id}/stats")
async def get_corpus_stats(corpus_id: str) -> dict[str, Any]:
    """Get statistics for a specific corpus."""
    client = get_memos_client()
    result = await client.get_corpus_stats(corpus_id)
    return _graceful(result)


@router.post("/corpus/{corpus_id}/process")
async def process_corpus(
    corpus_id: str,
    req: ProcessCorpusRequest,
) -> dict[str, Any]:
    """Trigger corpus processing (extract + clean + synthesize)."""
    client = get_memos_client()
    result = await client.process_corpus(
        corpus_id,
        enable_merge=req.enable_merge,
        enable_entity=req.enable_entity,
        enable_cross=req.enable_cross,
    )
    return _graceful(result)


@router.delete("/corpus/{corpus_id}")
async def delete_corpus(corpus_id: str) -> dict[str, Any]:
    """Delete a corpus."""
    client = get_memos_client()
    result = await client.delete_corpus(corpus_id)
    return _graceful(result)


# ── Training engine ─────────────────────────────────────────────────


@router.post("/memory/train")
async def train_memory(req: TrainMemoryRequest) -> dict[str, Any]:
    """Start a training task to create a memory version from corpus."""
    client = get_memos_client()
    result = await client.train_memory(
        corpus_id=req.corpus_id,
        memory_id=req.memory_id,
    )
    return _graceful(result)


@router.get("/memory/tasks")
async def list_training_tasks() -> dict[str, Any]:
    """List all training tasks."""
    client = get_memos_client()
    result = await client.list_training_tasks()
    return _graceful(result)


@router.get("/memory/tasks/{task_id}")
async def get_training_task(task_id: str) -> dict[str, Any]:
    """Get training task detail by ID."""
    client = get_memos_client()
    result = await client.get_training_task(task_id)
    return _graceful(result)


# ── Memory version management ───────────────────────────────────────


@router.get("/memory/list")
async def list_memories() -> dict[str, Any]:
    """List all trained memory versions."""
    client = get_memos_client()
    result = await client.list_memories()
    return _graceful(result)


@router.get("/memory/status")
async def get_memory_status() -> dict[str, Any]:
    """Get current active memory model status."""
    client = get_memos_client()
    result = await client.get_memory_status()
    return _graceful(result)


@router.post("/memory/switch")
async def switch_memory(req: SwitchMemoryRequest) -> dict[str, Any]:
    """Switch the active memory version."""
    client = get_memos_client()
    result = await client.switch_memory(req.memory_id)
    return _graceful(result)


@router.post("/memory/merge")
async def merge_memories(req: MergeMemoriesRequest) -> dict[str, Any]:
    """TIES merge multiple memory versions into one."""
    client = get_memos_client()
    result = await client.merge_memories(
        version_ids=req.version_ids,
        new_memory_id=req.new_memory_id,
        description=req.description,
    )
    return _graceful(result)


@router.delete("/memory/{memory_id}")
async def delete_memory(memory_id: str) -> dict[str, Any]:
    """Delete a memory version (cannot delete active version)."""
    client = get_memos_client()
    result = await client.delete_memory(memory_id)
    return _graceful(result)
