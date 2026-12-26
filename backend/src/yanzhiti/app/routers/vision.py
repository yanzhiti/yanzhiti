# -*- coding: utf-8 -*-
"""Camera vision API — device enumeration and frame capture.

Backs the "agent's eyes" capability: the frontend (or any local client)
can preview what the agent sees and grab frames programmatically. The
capture core is shared with the ``camera_capture`` / ``list_cameras``
agent tools in ``yanzhiti.agents.tools.camera_vision``.
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
from typing import List

from fastapi import APIRouter, HTTPException, Query, Response

from ...agents.tools.camera_vision import (
    _capture_frame_sync,
    _enumerate_cameras,
    _load_cv2,
)

router = APIRouter(prefix="/vision", tags=["vision"])


@router.get(
    "/status",
    summary="Whether the camera stack is available",
)
async def vision_status() -> dict:
    """Report whether OpenCV is installed so capture can work."""
    return {"opencv_installed": _load_cv2() is not None}


@router.get(
    "/cameras",
    response_model=List[dict],
    summary="List connected camera devices",
)
async def list_cameras() -> List[dict]:
    """Probe camera indices and return resolution info for each."""
    if _load_cv2() is None:
        raise HTTPException(
            503,
            detail="opencv-python is not installed on the server",
        )
    try:
        cameras = await _enumerate_cameras()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, detail=f"camera probe failed: {e!s}") from e
    return cameras


@router.get(
    "/capture",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}}},
    summary="Capture one JPEG frame from a camera",
)
async def capture_frame(
    camera_index: int = Query(0, ge=0, description="Camera device index"),
    width: int = Query(0, ge=0, description="Requested width (0 = default)"),
    height: int = Query(0, ge=0, description="Requested height (0 = default)"),
) -> Response:
    """Grab a single settled frame and stream it back as image/jpeg."""
    cv2 = _load_cv2()
    if cv2 is None:
        raise HTTPException(
            503,
            detail="opencv-python is not installed on the server",
        )
    fd, path = tempfile.mkstemp(prefix="vision_api_", suffix=".jpg")
    os.close(fd)
    try:
        await asyncio.to_thread(
            _capture_frame_sync,
            cv2,
            int(camera_index),
            path,
            int(width) if width else None,
            int(height) if height else None,
            8,
        )
        with open(path, "rb") as f:
            jpeg = f.read()
    except RuntimeError as e:
        raise HTTPException(404, detail=str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, detail=f"capture failed: {e!s}") from e
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    if not jpeg:
        raise HTTPException(500, detail="empty frame")
    return Response(content=jpeg, media_type="image/jpeg")
