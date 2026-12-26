#!/usr/bin/env python3
"""
Pixelle-Video Lite Worker - stdio JSON-lines protocol (v:1)

The worker is spawned by the DESK host process. It reads JSON commands from
stdin (one per line) and writes JSON events to stdout (one per line).
loguru logs go to stderr and are NOT part of the protocol.

Protocol (all output objects carry "v": 1):

  Input (stdin):
    {"type": "init", "config": {...}}                      # apply config overrides, init core
    {"type": "submit", "text": "...", "params": {...}}     # generate a video
    {"type": "ping"}                                       # health check
    {"type": "shutdown"}                                   # graceful exit

  Output (stdout):
    {"v":1, "type":"boot"}                                 # worker process alive
    {"v":1, "type":"ready", "pipelines":["standard"]}      # core initialized
    {"v":1, "type":"pong"}                                 # ping reply
    {"v":1, "type":"progress", "progress":0.5, ...}        # ProgressEvent mirror
    {"v":1, "type":"done", "video_path":"...", ...}        # generation succeeded
    {"v":1, "type":"err", "error":"..."}                   # generation failed
    {"v":1, "type":"bye"}                                  # shutting down

  submit params (forwarded to StandardPipeline):
    mode: "generate" | "fixed"           # fixed = split text, skip LLM narrations
    title: str                           # skip LLM title generation if provided
    n_scenes: int                        # scene count (generate mode)
    split_mode: str                      # "paragraph" | "sentence" (fixed mode)
    frame_template: str                  # e.g. "1080x1920/static_default.html"
    media_width / media_height: int      # storyboard media size
    tts_inference_mode: "local"
    tts_voice / tts_speed: str / float
    output_path: str                     # host-specified final video path
    task_id: str                         # host-specified task id (optional)
"""

import asyncio
import json
import os
import sys
from pathlib import Path

# --- Set PIXELLE_VIDEO_ROOT before importing pixelle_video ---
WORKER_DIR = Path(__file__).resolve().parent
os.environ.setdefault("PIXELLE_VIDEO_ROOT", str(WORKER_DIR))
if str(WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(WORKER_DIR))

from pixelle_video.config import config_manager  # noqa: E402
from pixelle_video.service import PixelleVideoCore  # noqa: E402

PROTOCOL_VERSION = 1


def emit(obj: dict) -> None:
    """Write one JSON line to stdout and flush immediately."""
    obj["v"] = PROTOCOL_VERSION
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, OSError):
        # Host closed the pipe; exit gracefully
        sys.exit(0)


def make_progress_callback(task_id: str):
    """Build a sync progress callback that mirrors ProgressEvent to stdout."""

    def callback(event) -> None:
        emit({
            "type": "progress",
            "task_id": task_id,
            "event_type": event.event_type,
            "progress": round(event.progress, 4),
            "frame_current": event.frame_current,
            "frame_total": event.frame_total,
            "step": event.step,
            "action": event.action,
        })

    return callback


async def handle_init(core: PixelleVideoCore, msg: dict) -> None:
    """Apply config overrides and initialize the core."""
    config_overrides = msg.get("config") or {}
    if config_overrides:
        config_manager.update(config_overrides)
        core.config = config_manager.config.to_dict()

    if not core._initialized:
        await core.initialize()

    emit({
        "type": "ready",
        "pipelines": list(core.pipelines.keys()),
        "project": core.project_name,
    })


async def handle_submit(core: PixelleVideoCore, msg: dict) -> None:
    """Run video generation and stream progress events."""
    text = msg.get("text", "")
    params = msg.get("params") or {}
    task_id = params.get("task_id")

    if not core._initialized:
        emit({"type": "err", "task_id": task_id,
              "error": "core not initialized; send {\"type\":\"init\"} first"})
        return

    cb = make_progress_callback(task_id)
    try:
        result = await core.generate_video(
            text=text,
            pipeline="standard",
            progress_callback=cb,
            **params,
        )
        emit({
            "type": "done",
            "task_id": task_id,
            "video_path": result.video_path,
            "duration": round(result.duration, 2),
            "file_size": result.file_size,
        })
    except Exception as e:
        import traceback
        emit({"type": "err", "task_id": task_id, "error": str(e),
              "traceback": traceback.format_exc()})


async def read_line(loop: asyncio.AbstractEventLoop) -> str:
    """Read one line from stdin in a worker thread (Windows-safe)."""
    return await loop.run_in_executor(None, sys.stdin.readline)


async def main() -> None:
    core = PixelleVideoCore()
    loop = asyncio.get_running_loop()

    # Signal that the worker process is alive (before init)
    emit({"type": "boot", "root": str(WORKER_DIR)})

    while True:
        raw = await read_line(loop)
        if not raw:
            # stdin closed by host
            break

        line = raw.strip()
        if not line:
            continue

        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            emit({"type": "err", "error": f"invalid JSON input: {e}"})
            continue

        msg_type = msg.get("type", "")

        if msg_type == "init":
            await handle_init(core, msg)
        elif msg_type == "submit":
            await handle_submit(core, msg)
        elif msg_type == "ping":
            emit({"type": "pong"})
        elif msg_type == "shutdown":
            emit({"type": "bye"})
            break
        else:
            emit({"type": "err", "error": f"unknown message type: {msg_type!r}"})

    await core.cleanup()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass