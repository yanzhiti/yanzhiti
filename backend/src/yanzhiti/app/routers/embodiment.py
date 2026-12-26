# -*- coding: utf-8 -*-
"""Embodiment API — scene memory, watcher control, frame archive.

Backs the physical-awareness capability: the console (or the agent via
tools) can start/stop the camera watcher, review scene memories and
change events, and fetch archived frames.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, Field

from ...embodiment import scene_memory
from ...embodiment.describe import vlm_available
from ...embodiment.watcher import WatchConfig, get_watcher

router = APIRouter(prefix="/embodiment", tags=["embodiment"])


class WatchStartRequest(BaseModel):
    """Body for ``POST /embodiment/watch/start``."""

    interval: float = Field(10.0, ge=2.0, le=600.0)
    sensitivity: float = Field(10.0, ge=1.0, le=100.0)
    cooldown: float = Field(60.0, ge=5.0, le=3600.0)
    describe: bool = False
    notify: bool = False
    camera_index: int = Field(0, ge=0)


class SnapRequest(BaseModel):
    """Body for ``POST /embodiment/snap``."""

    describe: bool = True
    question: str = ""
    camera_index: int = Field(0, ge=0)


@router.get("/status")
async def embodiment_status() -> Dict[str, Any]:
    """Watcher state, memory stats and VLM availability."""
    return {
        "watcher": get_watcher().status(),
        "memory": scene_memory.memory_stats(),
        "vlm_available": vlm_available(),
    }


@router.post("/watch/start")
async def watch_start(body: WatchStartRequest) -> Dict[str, Any]:
    """Start the background change-detection watcher."""
    try:
        return get_watcher().start(
            WatchConfig(
                interval=body.interval,
                sensitivity=body.sensitivity,
                cooldown=body.cooldown,
                describe=body.describe,
                notify=body.notify,
                camera_index=body.camera_index,
            ),
        )
    except RuntimeError as e:
        raise HTTPException(409, detail=str(e)) from e


@router.post("/watch/stop")
async def watch_stop() -> Dict[str, Any]:
    """Stop the background watcher."""
    return get_watcher().stop()


@router.get("/memories")
async def list_memories(
    kind: Optional[str] = Query(None, pattern="^(scene|event)$"),
    query: Optional[str] = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=500),
) -> Dict[str, Any]:
    """Timeline of remembered scenes/events, newest first."""
    if query:
        records = scene_memory.search_records(query, limit)
    else:
        records = scene_memory.list_records(kind=kind, limit=limit)
    return {"ok": True, "count": len(records), "records": records}


@router.get("/frames/{name}", response_class=Response)
async def get_frame(name: str) -> Response:
    """Serve one archived frame JPEG."""
    path = scene_memory.resolve_frame_path(name)
    if path is None:
        raise HTTPException(404, detail="frame not found")
    return Response(content=path.read_bytes(), media_type="image/jpeg")


@router.post("/snap")
async def snap(body: SnapRequest) -> Dict[str, Any]:
    """Capture one frame now; optionally describe and store it."""
    import asyncio
    import time

    from ...embodiment.describe import DescribeError, describe_image
    from ...embodiment.perception import capture_frame, save_frame_jpeg

    frame = await asyncio.to_thread(capture_frame, body.camera_index)
    if frame is None:
        raise HTTPException(503, detail="camera unavailable")
    path = scene_memory.frames_dir() / f"scene_{int(time.time() * 1000)}.jpg"
    if not save_frame_jpeg(frame, str(path)):
        raise HTTPException(500, detail="failed to encode frame")
    description = ""
    describe_error = ""
    if body.describe:
        try:
            description = await describe_image(
                str(path),
                body.question.strip() or None,
            )
        except DescribeError as e:
            describe_error = str(e)
    record = scene_memory.append_record(
        kind="scene",
        image=str(path),
        description=description,
        camera_index=body.camera_index,
    )
    return {
        "ok": True,
        "record": record,
        "describe_error": describe_error,
        "frame_url": f"/api/embodiment/frames/{path.name}",
    }
