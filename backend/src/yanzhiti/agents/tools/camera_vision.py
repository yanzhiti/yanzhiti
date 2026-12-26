# -*- coding: utf-8 -*-
"""Camera/webcam tools — give the agent eyes on the physical world.

Capture strategy borrowed from the open-source ``usb-webcam-mcp``
(lifemate-ai/embodied-gemini, MIT): OpenCV ``VideoCapture`` plus several
warm-up grabs so auto-exposure settles, then one JPEG frame.
Result shape follows the local ``desktop_screenshot`` tool: the frame is
saved under the workspace directory and returned as a ``DataBlock`` with a
``file://`` URL, which every provider formatter converts to base64 for
the VLM — so the agent literally sees what the camera sees.
"""

import asyncio
import json
import os
import sys
import time

from yanzhiticore.message import (
    DataBlock,
    TextBlock,
    ToolResultState,
    URLSource,
)
from yanzhiticore.tool import ToolChunk

from ...config.context import get_current_workspace_dir
from ...constant import WORKING_DIR
from ...runtime.tool_registry import tool_descriptor
from .file_io import _path_to_file_url

_MAX_PROBE_INDEX = 5

# Mean luminance below which the scene is reported as dark so the agent
# says "it's dark" instead of hallucinating content from a black frame.
_DARK_SCENE_MEAN = 20.0


def _load_cv2():
    """Import cv2 with log noise suppressed; return None if missing."""
    os.environ.setdefault("OPENCV_LOG_LEVEL", "OFF")
    os.environ.setdefault("OPENCV_VIDEOIO_DEBUG", "0")
    try:
        import cv2  # noqa: PLC0415
    except ImportError:
        return None
    return cv2


def _backend_for_platform(cv2):
    """MSMF hangs on many cheap Windows webcams; DirectShow is reliable."""
    if sys.platform == "win32":
        return cv2.CAP_DSHOW
    return cv2.CAP_ANY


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


def _probe_camera_sync(cv2, index: int) -> dict | None:
    """Open one camera index and report its resolution, None if absent."""
    cap = cv2.VideoCapture(index, _backend_for_platform(cv2))
    try:
        if not cap.isOpened():
            return None
        return {
            "index": index,
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
        }
    finally:
        cap.release()


def _capture_frame_sync(
    cv2,
    camera_index: int,
    path: str,
    width: int | None,
    height: int,
    warmup_frames: int,
) -> tuple[int, int]:
    """Grab one settled frame from ``camera_index`` and write JPEG bytes.

    Cheap webcams open with under-exposed first frames (auto-exposure has
    not converged), so warm-up grabs are interleaved with short sleeps and
    a near-black final frame triggers extra settle rounds.
    """
    cap = cv2.VideoCapture(camera_index, _backend_for_platform(cv2))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open camera at index {camera_index}")
    try:
        if width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
        if height:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
        frame = None
        for _ in range(max(1, int(warmup_frames))):
            ret, frame = cap.read()
            if not ret:
                frame = None
            time.sleep(0.04)
        if frame is None:
            raise RuntimeError(
                f"Camera at index {camera_index} opened but produced no frame",
            )
        for _ in range(3):
            if frame.mean() >= 6.0:
                break
            time.sleep(0.35)
            ret, frame = cap.read()
            if not ret:
                break
        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or frame.shape[1]
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or frame.shape[0]
        brightness = round(float(frame.mean()), 1)
        ok, buf = cv2.imencode(
            ".jpg",
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), 90],
        )
        if not ok:
            raise RuntimeError("Failed to encode captured frame as JPEG")
        with open(path, "wb") as f:
            f.write(buf.tobytes())
        return actual_w, actual_h, brightness
    finally:
        cap.release()


async def _enumerate_cameras() -> list[dict]:
    cv2 = _load_cv2()
    if cv2 is None:
        raise ImportError("opencv-python is not installed")
    misses = 0
    found: list[dict] = []
    for index in range(_MAX_PROBE_INDEX):
        cam = await asyncio.to_thread(_probe_camera_sync, cv2, index)
        if cam is None:
            misses += 1
            if found and misses >= 2:
                break
        else:
            misses = 0
            found.append(cam)
    return found


@tool_descriptor(async_execution=True)
async def list_cameras() -> ToolChunk:
    """List camera devices connected to this machine.

    These cameras are the agent's eyes into the physical world. Use this
    before ``camera_capture`` when unsure which camera index to use.

    Returns:
        `ToolChunk`:
            JSON with ``ok`` and ``cameras`` (each with ``index``,
            ``width``, ``height``).
    """
    cv2 = _load_cv2()
    if cv2 is None:
        return _tool_error(
            "list_cameras requires 'opencv-python'. "
            "Install with: pip install opencv-python",
        )
    try:
        cameras = await _enumerate_cameras()
    except Exception as e:  # noqa: BLE001
        return _tool_error(f"list_cameras failed: {e!s}")
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {"ok": True, "cameras": cameras},
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )


@tool_descriptor(requires_sandbox=("file_write",), async_execution=True)
async def camera_capture(
    path: str = "",
    camera_index: int = 0,
    width: int = 0,
    height: int = 0,
    warmup_frames: int = 8,
) -> ToolChunk:
    """Take a photo with the local webcam so you can see the physical world.

    The captured frame is returned as an image directly visible to you —
    describe what you see, reason about it, or act on it with other tools.
    Use ``list_cameras`` first if ``camera_index=0`` fails.

    Args:
        path (`str`):
            Optional save location. Defaults to the current workspace
            directory; ``.jpg`` is appended automatically.
        camera_index (`int`):
            Camera device index (default 0, the first camera).
        width (`int`):
            Optional requested frame width in pixels (0 = camera default).
        height (`int`):
            Optional requested frame height in pixels (0 = camera default).
        warmup_frames (`int`):
            Frames to discard first so auto-exposure settles (default 8).

    Returns:
        `ToolChunk`:
            An image block of the captured frame plus JSON with ``ok``,
            ``path``, ``width``, ``height``, ``camera_index`` and
            ``brightness_mean``. When the scene is dark
            (``dark_scene: true``) report that honestly instead of
            guessing at invisible content.
    """
    cv2 = _load_cv2()
    if cv2 is None:
        return _tool_error(
            "camera_capture requires 'opencv-python'. "
            "Install with: pip install opencv-python",
        )

    path = (path or "").strip()
    if not path:
        base_dir = get_current_workspace_dir() or WORKING_DIR
        path = os.path.join(
            str(base_dir),
            f"camera_capture_{int(time.time())}.jpg",
        )
    if not path.lower().endswith((".jpg", ".jpeg")):
        path = path.rstrip("/\\") + ".jpg"

    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)

    try:
        actual_w, actual_h, brightness = await asyncio.to_thread(
            _capture_frame_sync,
            cv2,
            int(camera_index),
            path,
            int(width) if width else None,
            int(height) if height else None,
            int(warmup_frames),
        )
    except Exception as e:  # noqa: BLE001
        return _tool_error(
            f"camera_capture failed on index {camera_index}: {e!s}. "
            f"Tip: use list_cameras to find valid indices.",
        )

    dark_scene = brightness < _DARK_SCENE_MEAN
    message = (
        "Frame captured but the scene is very dark — likely a light is "
        "off or the lens is blocked; say so instead of guessing."
        if dark_scene
        else "Frame captured; this is what you see right now."
    )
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
                text=json.dumps(
                    {
                        "ok": True,
                        "path": os.path.abspath(path),
                        "width": actual_w,
                        "height": actual_h,
                        "camera_index": int(camera_index),
                        "brightness_mean": brightness,
                        "dark_scene": dark_scene,
                        "message": message,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            ),
        ],
    )
