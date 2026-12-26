# -*- coding: utf-8 -*-
"""Camera frame capture and cheap local change detection.

Fast reflection layer (System 1): plain OpenCV frame grabbing plus a
grayscale mean-difference score. No model calls here — VLM confirmation
(System 2) happens in :mod:`yanzhiti.embodiment.describe`.
"""

from __future__ import annotations

import os
import time
from typing import Tuple

import numpy as np

__all__ = [
    "capture_frame",
    "to_diff_key",
    "diff_score",
    "diff_score_normalized",
    "diff_region",
    "save_frame_jpeg",
]

#: :func:`diff_score` returns a mean absolute pixel difference in the *raw*
#: 0-255 range, but every downstream consumer of perception error
#: (``Perception.error``, ``PhysicsProbe.sense``, ``record_perception_error``)
#: is specified on a normalised 0-1 scale. Passing the raw value through
#: silently disables the pain probe (``error > 0.8`` would require a
#: 0.8/255 frame difference, which never happens). Use
#: :func:`diff_score_normalized` when feeding the negentropy system.
_RAW_DIFF_MAX = 255.0


def _load_cv2():
    os.environ.setdefault("OPENCV_LOG_LEVEL", "OFF")
    os.environ.setdefault("OPENCV_VIDEOIO_DEBUG", "0")
    import cv2  # noqa: PLC0415

    return cv2


def _backend_for_platform(cv2):
    import sys

    if sys.platform == "win32":
        return cv2.CAP_DSHOW
    return cv2.CAP_ANY


def capture_frame(
    camera_index: int = 0,
    warmup_frames: int = 6,
    width: int | None = None,
    height: int | None = None,
) -> np.ndarray | None:
    """Grab one settled BGR frame; ``None`` when the camera is unusable."""
    cv2 = _load_cv2()
    cap = cv2.VideoCapture(camera_index, _backend_for_platform(cv2))
    if not cap.isOpened():
        return None
    try:
        if width:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(width))
        if height:
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(height))
        frame = None
        for _ in range(max(1, warmup_frames)):
            ret, frame = cap.read()
            if not ret:
                frame = None
            time.sleep(0.03)
        return frame
    finally:
        cap.release()


def to_diff_key(
    frame: np.ndarray,
    size: Tuple[int, int] = (320, 240),
) -> np.ndarray:
    """Downscaled grayscale projection used for frame comparison."""
    cv2 = _load_cv2()
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, size, interpolation=cv2.INTER_AREA)


def diff_score(prev: np.ndarray, cur: np.ndarray) -> float:
    """Mean absolute pixel difference between two diff keys (0-255)."""
    if prev is None or cur is None:
        return 0.0
    if prev.shape != cur.shape:
        return 255.0
    return float(np.mean(np.abs(prev.astype(int) - cur.astype(int))))


def diff_score_normalized(prev: np.ndarray, cur: np.ndarray) -> float:
    """Same as :func:`diff_score` but scaled to ``[0, 1]``.

    This is the form the negentropy system expects: ``Perception.error``,
    ``PhysicsProbe.sense``'s pain threshold and
    ``ErrorLedger.record_perception_error`` are all specified on 0-1.
    A shape mismatch (a camera resolution change) saturates to 1.0, which
    correctly reads as "the world changed completely".
    """
    return min(1.0, diff_score(prev, cur) / _RAW_DIFF_MAX)


def diff_region(
    prev: np.ndarray,
    cur: np.ndarray,
    grid: int = 4,
) -> Tuple[Tuple[int, int, int, int], float]:
    """Locate where the frame changed, in ``diff key`` pixel coordinates.

    ``diff_score`` is a single global scalar — it says *that* something moved
    but not *where*.  Downstream consumers (the VLM ROI crop, and any region
    oriented action such as ``attend_region``) need a location, so this
    splits the frame into a ``grid x grid`` lattice, finds the cell with the
    largest mean absolute difference, and returns that cell as a bounding box
    plus its normalised intensity.

    Args:
        prev: previous diff key (or ``None`` for a cold start).
        cur: current diff key.
        grid: lattice resolution per axis.

    Returns:
        ``((x, y, w, h), intensity)`` — the bbox of the most-changed cell and
        its normalised 0-1 intensity.  A cold start or shape mismatch returns
        the full frame with the corresponding global intensity.
    """
    if cur is None:
        return (0, 0, 0, 0), 0.0
    h, w = cur.shape[:2]
    if prev is None or prev.shape != cur.shape:
        intensity = 0.0 if prev is None else 1.0
        return (0, 0, int(w), int(h)), intensity

    delta = np.abs(prev.astype(int) - cur.astype(int))
    grid = max(1, int(grid))
    cell_h = max(1, h // grid)
    cell_w = max(1, w // grid)

    best_score = -1.0
    best_box = (0, 0, int(cell_w), int(cell_h))
    for gy in range(grid):
        for gx in range(grid):
            y0 = gy * cell_h
            x0 = gx * cell_w
            # The last row/column absorbs the remainder so the lattice
            # always covers the whole frame exactly once.
            y1 = h if gy == grid - 1 else y0 + cell_h
            x1 = w if gx == grid - 1 else x0 + cell_w
            cell = delta[y0:y1, x0:x1]
            if cell.size == 0:
                continue
            score = float(np.mean(cell))
            if score > best_score:
                best_score = score
                best_box = (int(x0), int(y0), int(x1 - x0), int(y1 - y0))

    return best_box, min(1.0, max(0.0, best_score / _RAW_DIFF_MAX))


def save_frame_jpeg(frame: np.ndarray, path: str, quality: int = 85) -> bool:
    cv2 = _load_cv2()
    ok, buf = cv2.imencode(
        ".jpg",
        frame,
        [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)],
    )
    if not ok:
        return False
    with open(path, "wb") as f:
        f.write(buf.tobytes())
    return True
