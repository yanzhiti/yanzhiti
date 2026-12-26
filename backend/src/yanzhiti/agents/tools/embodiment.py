# -*- coding: utf-8 -*-
"""Embodied agent tools — look, remember, recall, watch.

Gives the agent persistent awareness of the physical world: captures go
through the VLM and land in scene memory, and a background watcher can
record changes autonomously.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any, Dict, List

from yanzhiticore.message import (
    DataBlock,
    TextBlock,
    ToolResultState,
    URLSource,
)
from yanzhiticore.tool import ToolChunk

from ...constant import WORKING_DIR
from ...runtime.tool_registry import tool_descriptor
from ..tools.file_io import _path_to_file_url

DEFAULT_LOOK_PROMPT = (
    "用一两句话客观描述这个摄像头画面：场景、人物动作、重要物品及其状态。"
)


def _tool_error(msg: str) -> ToolChunk:
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": False, "error": msg},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )


@tool_descriptor(requires_sandbox=("file_write",), async_execution=True)
async def look_and_remember(question: str = "") -> ToolChunk:
    """Look through the camera right now, remember the scene, and report.

    The frame is described by the vision model (both a text summary and a
    structured object list), stored into scene memory with a timestamp, and
    returned as an image you can see yourself.  The structured data is also
    merged into the persistent scene‑graph so that later queries like
    ``where is the water cup`` can answer.

    Args:
        question (`str`):
            Optional focus question for the description (e.g. "桌上有没有水杯").

    Returns:
        `ToolChunk`:
            Image block of what you saw plus JSON with ``ok``,
            ``description``, ``ts``, ``objects`` and ``memory`` stats.
    """
    from ...embodiment import scene_memory
    from ...embodiment.describe import (
        DescribeError,
        analyze_scene,
        describe_image,
    )
    from ...embodiment.perception import capture_frame, save_frame_jpeg
    from ...embodiment.scene_graph import update_from_summary

    frame = await asyncio.to_thread(capture_frame, 0)
    if frame is None:
        return _tool_error(
            "camera unavailable — call list_cameras to check devices",
        )

    frames_dir = scene_memory.frames_dir()
    path = os.path.join(
        str(frames_dir),
        f"scene_{int(time.time() * 1000)}.jpg",
    )
    if not save_frame_jpeg(frame, path):
        return _tool_error("failed to encode captured frame")

    description = ""
    objects: List[Dict[str, Any]] = []
    describe_error_msg = ""
    # 1️⃣ First, try the original describe_image for backward compatibility
    try:
        description = await describe_image(
            path,
            question.strip() or DEFAULT_LOOK_PROMPT,
        )
        objects = []
    except DescribeError as e:
        describe_error_msg = str(e)
        # 2️⃣ Fall back to structured analysis (scene‑graph enrichment)
        try:
            result = await analyze_scene(path, question.strip())
            description = result.get("summary", "")
            objects = result.get("objects", [])
            # Graph already updated via update_from_summary called below
        except DescribeError:
            description = ""
            objects = []

    # Persist to scene memory
    record = scene_memory.append_record(
        kind="scene",
        image=path,
        description=description,
        camera_index=0,
    )

    # Persist the structured result into the scene‑graph (best‑effort;
    # if the VLM returned nothing we keep the existing graph).
    if description or objects:
        update_from_summary(description, objects, record["ts"])

    payload_note = ""
    if description:
        message = description
    else:
        payload_note = (
            f"(no VLM description: {describe_error_msg})"
            if describe_error_msg
            else ("(no VLM description)" if not objects else "")
        )
        message = "Scene captured and remembered " + payload_note
    payload: Dict[str, Any] = {
        "ok": True,
        "ts": record["ts"],
        "description": description,
        "objects": objects,
        "path": path,
        "memory": scene_memory.memory_stats(),
        "message": message,
    }
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            DataBlock(
                source=URLSource(
                    url=_path_to_file_url(path),
                    media_type="image/jpeg",
                ),
                name=os.path.basename(path),
            ),
            TextBlock(
                type="text",
                text=json.dumps(payload, ensure_ascii=False, indent=2),
            ),
        ],
    )


@tool_descriptor(async_execution=True)
async def recall_scenes(query: str = "", limit: int = 5) -> ToolChunk:
    """Search remembered camera scenes and events.

    Use when the user asks what happened earlier or where something was.

    Args:
        query (`str`):
            Keyword to match in scene descriptions (empty = latest).
        limit (`int`):
            Max records to return (default 5).

    Returns:
        `ToolChunk`:
            JSON list of records (ts, kind, description, image path).
    """
    from ...embodiment import scene_memory

    if query.strip():
        records = scene_memory.search_records(query.strip(), limit)
    else:
        records = scene_memory.list_records(limit=limit)
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": True, "count": len(records), "records": records},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )


@tool_descriptor(async_execution=True)
async def what_changed(limit: int = 10) -> ToolChunk:
    """List recent physical-world change events detected by the watcher.

    Args:
        limit (`int`):
            Max events to return (default 10).

    Returns:
        `ToolChunk`:
            JSON with recent change events (timestamped, with
            descriptions when the watcher runs with describe enabled).
    """
    from ...embodiment import scene_memory

    records = scene_memory.list_records(kind="event", limit=limit)
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": True, "count": len(records), "events": records},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )


@tool_descriptor(async_execution=True)
async def start_watching(
    interval: float = 10.0,
    sensitivity: float = 10.0,
    cooldown: float = 60.0,
    describe: bool = False,
    notify: bool = False,
) -> ToolChunk:
    """Start background camera monitoring for physical-world changes.

    The watcher grabs frames every ``interval`` seconds and records an
    event whenever the scene changes beyond ``sensitivity`` (0-255 mean
    pixel difference), at most once per ``cooldown`` seconds. Use
    `what_changed` later to review, or `stop_watching` to stop.
    Set `describe=True` to spend VLM tokens on describing each change.
    Set `notify=True` to also push each event into the console inbox
    so the user gets notified proactively.

    Args:
        interval (`float`):
            Seconds between frame checks (default 10).
        sensitivity (`float`):
            Mean pixel diff that counts as a change (default 10).
        cooldown (`float`):
            Minimum seconds between recorded events (default 60).
        describe (`bool`):
            Ask the VLM to describe each event (default False).
        notify (`bool`):
            Push each event to the user's inbox (default False).

    Returns:
        `ToolChunk`:
            JSON watcher status.
    """
    from ...embodiment.watcher import WatchConfig, get_watcher

    try:
        status = get_watcher().start(
            WatchConfig(
                interval=max(2.0, float(interval)),
                sensitivity=float(min(max(sensitivity, 1.0), 100.0)),
                cooldown=max(5.0, float(cooldown)),
                describe=bool(describe),
                notify=bool(notify),
                camera_index=0,
            ),
        )
    except RuntimeError as e:
        return _tool_error(str(e))
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": True, "watcher": status},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )


@tool_descriptor(async_execution=True)
async def stop_watching() -> ToolChunk:
    """Stop the background camera watcher."""
    from ...embodiment.watcher import get_watcher

    status = get_watcher().stop()
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": True, "watcher": status},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )
