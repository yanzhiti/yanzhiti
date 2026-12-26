# -*- coding: utf-8 -*-
"""GUI vision backends for YANZHITI computer-control.

Dual-engine detection (ported from the GroundingDinoAgent pattern):

1. RapidOCR finds all text blocks on a screenshot (fast, CPU).
2. GroundingDINO (``IDEA-Research/grounding-dino-tiny``) optionally verifies
   that an OCR region is actually a button by running on a small crop.

Both engines are lazily loaded singletons guarded by a ``threading.Lock``;
screenshots are captured with ``mss``.  Coordinate output is in physical
screen pixels, consistent with ``pyautogui`` (DPI awareness is enabled on
Windows at import time).
"""

from __future__ import annotations

import logging
import os
import platform
import threading
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image

logger = logging.getLogger(__name__)

# ── Windows DPI awareness: keep mss capture + pyautogui in physical px ──
if platform.system() == "Windows":
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)  # system DPI aware
        except Exception:  # pragma: no cover - older Windows
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # pragma: no cover - non-Windows
        pass

# Model resolution: local copy first, then HuggingFace (auto-download,
# persisted in the HF cache).
_LOCAL_MODEL_DIR = os.path.join(
    str(Path.home()),
    ".yanzhiti",
    "models",
    "grounding-dino-tiny",
)
GROUNDINGDINO_MODEL_ID = (
    _LOCAL_MODEL_DIR
    if os.path.isdir(_LOCAL_MODEL_DIR)
    else "IDEA-Research/grounding-dino-tiny"
)

# Quick existence probe so ``gui_status`` can report state without loading.
_HF_CACHE_HINT = os.path.join(
    str(Path.home()),
    ".cache",
    "huggingface",
    "hub",
    "models--IDEA-Research--grounding-dino-tiny",
)


def groundingdino_present() -> bool:
    """True if the DINO weights are already available locally/cached."""
    return os.path.isdir(_LOCAL_MODEL_DIR) or os.path.isdir(_HF_CACHE_HINT)


# ---------------------------------------------------------------------------
# Screenshot
# ---------------------------------------------------------------------------

def capture_full_screen(save_path: str = "") -> Image.Image:
    """Capture the combined desktop (all monitors) as a PIL RGB image.

    If *save_path* is non-empty, the PNG is also written there.  Returns
    the image so callers can OCR it in the same pass.
    """
    import mss

    with mss.mss() as sct:
        monitor = sct.monitors[0]  # union of all monitors
        shot = sct.grab(monitor)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
    if save_path:
        img.save(save_path, "PNG")
    return img


# ---------------------------------------------------------------------------
# RapidOCR engine (text detection)
# ---------------------------------------------------------------------------

class OCRService:
    """Thread-safe RapidOCR singleton."""

    _instance: Optional["OCRService"] = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._reader: Any = None
        self.ready = False
        self.error: str = ""

    def init(self) -> bool:
        if self.ready:
            return True
        with self._lock:
            if self.ready:
                return True
            try:
                from rapidocr_onnxruntime import RapidOCR

                t0 = time.time()
                self._reader = RapidOCR()
                self.ready = True
                logger.info("RapidOCR ready in %.1fs", time.time() - t0)
            except Exception as exc:  # pragma: no cover - env dependent
                self.error = f"RapidOCR init failed: {exc!s}"
                logger.error(self.error, exc_info=True)
        return self.ready

    def recognize(self, image: Image.Image) -> list[dict]:
        """OCR *image*, returning ``[{text, box, conf}]`` with
        ``box = [x1, y1, x2, y2]`` (physical screen pixels)."""
        if not self.init():
            return []
        try:
            result, _ = self._reader(np.array(image.convert("RGB")))
        except Exception as exc:  # pragma: no cover - env dependent
            logger.error("RapidOCR recognize failed: %s", exc)
            return []
        if not result:
            return []
        out = []
        for bbox, text, conf in result:
            pts = [p for p in bbox]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            out.append(
                {
                    "text": str(text).strip(),
                    "conf": float(conf),
                    "box": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))],
                },
            )
        return out


def _get_ocr() -> OCRService:
    global _OCR
    if _OCR is None:
        _OCR = OCRService()
    return _OCR


_OCR: Optional[OCRService] = None


# ---------------------------------------------------------------------------
# GroundingDINO engine (visual verification of button crops)
# ---------------------------------------------------------------------------

class GroundingDetector:
    """GroundingDINO-tiny open-vocabulary detector (CPU-friendly, lazy)."""

    _instance: Optional["GroundingDetector"] = None
    _lock = threading.Lock()

    def __init__(self, model_id: str = GROUNDINGDINO_MODEL_ID) -> None:
        self.model_id = model_id
        self.device = "cpu"
        self.processor: Any = None
        self.model: Any = None
        self.ready = False
        self.error = ""
        self.loading = False

    def init(self) -> bool:
        if self.ready:
            return True
        if self.loading:  # another thread is downloading/loading
            return False
        with self._lock:
            if self.ready:
                return True
            self.loading = True
            try:
                import torch  # noqa: F401  (availability check)
                from transformers import (
                    AutoModelForZeroShotObjectDetection,
                    AutoProcessor,
                )

                if torch.cuda.is_available():
                    self.device = "cuda"
                t0 = time.time()
                logger.info("Loading GroundingDINO: %s", self.model_id)
                self.processor = AutoProcessor.from_pretrained(self.model_id)
                self.model = AutoModelForZeroShotObjectDetection.from_pretrained(
                    self.model_id,
                )
                self.model.to(self.device)
                self.model.eval()
                self.ready = True
                logger.info(
                    "GroundingDINO ready on %s in %.1fs",
                    self.device,
                    time.time() - t0,
                )
            except Exception as exc:  # pragma: no cover - env dependent
                self.error = f"GroundingDINO load failed: {exc!s}"
                logger.error(self.error, exc_info=True)
            finally:
                self.loading = False
        return self.ready

    def detect(
        self,
        image: Image.Image,
        text_prompt: str,
        box_threshold: float = 0.10,
        text_threshold: float = 0.20,
    ) -> list[tuple[int, int, int, int, str, float]]:
        """Detect objects matching *text_prompt*; returns
        ``[(x1, y1, x2, y2, label, score)]`` in image-local pixels."""
        if not self.init():
            return []
        import torch

        prompt = text_prompt.strip()
        if not prompt.endswith("."):
            prompt += "."

        inputs = self.processor(
            images=image,
            text=prompt,
            return_tensors="pt",
        ).to(self.device)

        with torch.no_grad():
            outputs = self.model(**inputs)

        try:  # transformers 5.x: threshold kwarg
            results = self.processor.post_process_grounded_object_detection(
                outputs,
                inputs["input_ids"],
                threshold=box_threshold,
                text_threshold=text_threshold,
                target_sizes=[image.size[::-1]],  # (H, W)
            )
        except TypeError:  # transformers 4.x: box_threshold kwarg
            results = self.processor.post_process_grounded_object_detection(
                outputs,
                inputs["input_ids"],
                box_threshold=box_threshold,
                text_threshold=text_threshold,
                target_sizes=[image.size[::-1]],
            )

        detections: list[tuple[int, int, int, int, str, float]] = []
        if results:
            result = results[0]
            boxes = result.get("boxes", [])
            scores = result.get("scores", [])
            labels = result.get("text_labels", result.get("labels", []))
            for box, score, label in zip(boxes, scores, labels):
                x1, y1, x2, y2 = [int(v) for v in box.tolist()]
                if isinstance(label, int):
                    label = f"class_{label}"
                elif label is None:
                    label = ""
                detections.append((x1, y1, x2, y2, str(label), float(score)))
        return detections

    def verify_region(
        self,
        full_image: Image.Image,
        region: tuple[int, int, int, int],
        text_prompt: str = "a button",
        box_threshold: float = 0.10,
        padding: int = 30,
    ) -> float:
        """Run DINO on a small crop around *region* and return the max score
        (0.0 if nothing matched).  Small crops are far more reliable than
        full-screen inference for DINO-tiny on CPU."""
        if not self.ready:
            return 0.0
        x1, y1, x2, y2 = region
        w, h = full_image.size
        cx1 = max(0, x1 - padding)
        cy1 = max(0, y1 - padding)
        cx2 = min(w, x2 + padding)
        cy2 = min(h, y2 + padding)
        crop = full_image.crop((cx1, cy1, cx2, cy2))
        detections = self.detect(crop, text_prompt, box_threshold=box_threshold)
        return max((d[5] for d in detections), default=0.0)


def _get_detector() -> GroundingDetector:
    global _DETECTOR
    if _DETECTOR is None:
        _DETECTOR = GroundingDetector()
    return _DETECTOR


_DETECTOR: Optional[GroundingDetector] = None


# ---------------------------------------------------------------------------
# Combined element finding
# ---------------------------------------------------------------------------

# Exclude text that is clearly not a clickable label (ported subset).
_EXCLUDE_CN = ["拒绝", "取消", "否", "不确定", "关闭", "已运行", "运行中"]
_EXCLUDE_EN = ["reject", "cancel", "abort", "close", "discard", "decline"]


def _is_clickable_text(text: str, max_length: int = 12) -> bool:
    text = text.strip()
    if not text or len(text) > max_length:
        return False
    lower = text.lower()
    if any(kw in text for kw in _EXCLUDE_CN) or any(
        kw in lower for kw in _EXCLUDE_EN
    ):
        return False
    # Skip obvious code/format characters (not UI labels).
    for ch in text:
        if ch in "='\"#(){};/\\><@*&%$+-.,!?:·•→…":
            return False
    return True


def find_element(
    image: Image.Image,
    text: str = "",
    description: str = "",
    verify: bool = True,
    limit: int = 20,
) -> dict:
    """Locate a UI element on *image*.

    Matching strategy:
    1. OCR every text block; fuzzy-contains match against *text* (or any
       OCR text when only *description* is given, e.g. the LLM describes
       what it wants).
    2. When *verify* is True and DINO is loaded, score each candidate's
       crop with ``"a button"``; combine OCR conf + DINO score.
    3. Return the best candidate ``{text, center, box, score, verified}``,
       or ``{"found": False}``.

    Coordinates are physical screen pixels.
    """
    ocr = _get_ocr()
    results = ocr.recognize(image)
    target = (text or description or "").strip().lower()

    scored = []
    for r in results:
        t = r["text"]
        if not t:
            continue
        t_lower = t.lower()
        if target:
            if target not in t_lower:
                continue
        elif not _is_clickable_text(t):
            continue
        x1, y1, x2, y2 = r["box"]
        center = [(x1 + x2) // 2, (y1 + y2) // 2]
        scored.append(
            {
                "text": t[:30],
                "center": center,
                "box": [x1, y1, x2, y2],
                "conf": r["conf"],
                "dino_score": 0.0,
            },
        )

    if not scored:
        # Visual-only fallback: DINO full-screen search by description.
        if description and _get_detector().init():
            dets = _get_detector().detect(
                image,
                description + " button",
                box_threshold=0.15,
            )
            for x1, y1, x2, y2, label, score in dets:
                scored.append(
                    {
                        "text": label[:30] or description,
                        "center": [(x1 + x2) // 2, (y1 + y2) // 2],
                        "box": [x1, y1, x2, y2],
                        "conf": 0.0,
                        "dino_score": score,
                    },
                )

    if not scored:
        return {"found": False, "reason": "no matching element on screen"}

    if verify:
        det = _get_detector()
        if det.init():
            for c in scored[:limit]:
                try:
                    c["dino_score"] = det.verify_region(
                        image,
                        tuple(c["box"]),
                        text_prompt="a button",
                        box_threshold=0.10,
                    )
                except Exception:  # pragma: no cover - robustness
                    c["dino_score"] = 0.0

    def _score(c: dict) -> float:
        return c["conf"] * 0.5 + c["dino_score"] * 1.0

    scored.sort(key=_score, reverse=True)
    best = scored[0]
    best["score"] = round(_score(best), 3)
    best["verified"] = bool(verify and best["dino_score"] >= 0.2)
    best["found"] = True
    if len(scored) > 1:
        best["alternatives"] = [
            {
                "text": c["text"],
                "center": c["center"],
                "conf": round(c["conf"], 3),
                "dino_score": round(c["dino_score"], 3),
            }
            for c in scored[1 : min(limit, 6)]
        ]
    return best
