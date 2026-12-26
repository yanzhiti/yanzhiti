# -*- coding: utf-8 -*-
"""gui_* tools: operate the Windows desktop like a human user.

Primitives the LLM drives an iterative loop with:

    gui_status      → backend readiness (OCR / pyautogui / GroundingDINO /
                      KiCad path) — call first to pick a strategy
    gui_screen_text → OCR dump of what's on screen (text + coordinates)
    gui_find        → locate a UI element by text/description (DINO verify)
    gui_click       → click coordinates or a text label
    gui_type        → type text into the focused field
    gui_press       → hotkey combos (e.g. "ctrl+s")
    gui_scroll      → mouse wheel

All blocking work (pyautogui, OCR, DINO forward) runs in a worker thread;
action tools are serialized by an ``asyncio.Lock`` so parallel calls cannot
interleave input events.

Governance: every gui_* tool maps to the single policy name ``GuiAct``
(type "gui").  The first call hits the user rule ``GuiAct(*) → ask``;
after the user approves, a session rule allows all subsequent GUI actions.
"""

from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import platform
import time
from typing import Any

from yanzhiticore.tool import ToolChunk
from yanzhiticore.message import TextBlock, ToolResultState

from ...runtime.tool_registry import tool_descriptor
from . import gui_vision

logger = logging.getLogger(__name__)

# Serialize mouse/keyboard actions so concurrent tool calls cannot interleave.
_ACTION_LOCK = asyncio.Lock()


def _tool_chunk(payload: dict[str, Any]) -> ToolChunk:
    return ToolChunk(
        is_last=True,
        state=ToolResultState.SUCCESS,
        content=[
            TextBlock(
                type="text",
                text=json.dumps(payload, ensure_ascii=False),
            ),
        ],
    )


def _tool_ok(message: str, extra: dict[str, Any] | None = None) -> ToolChunk:
    payload: dict[str, Any] = {"ok": True, "message": message}
    if extra:
        payload.update(extra)
    return _tool_chunk(payload)


def _tool_error(msg: str) -> ToolChunk:
    return _tool_chunk({"ok": False, "error": msg})


def _pyautogui():
    import pyautogui  # type: ignore

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
    return pyautogui


def _probe_kicad() -> str:
    """Locate the KiCad executable, or return ''."""
    if platform.system() != "Windows":
        return ""
    patterns = [
        r"C:\Program Files\KiCad\*\bin\kicad.exe",
        r"C:\Program Files (x86)\KiCad\*\bin\kicad.exe",
    ]
    for pat in patterns:
        hits = glob.glob(pat)
        if hits:
            return hits[0]
    return ""


def _backend_status() -> dict[str, Any]:
    ocr = gui_vision._get_ocr()
    dino = gui_vision._get_detector()
    status: dict[str, Any] = {
        "ocr": "ready" if ocr.ready else ("error" if ocr.error else "not_loaded"),
        "pyautogui": "ok",
        "dino": (
            "ready"
            if dino.ready
            else (
                "loading"
                if dino.loading
                else (
                    "error"
                    if dino.error
                    else (
                        "not_downloaded"
                        if not gui_vision.groundingdino_present()
                        else "not_loaded"
                    )
                )
            )
        ),
        "platform": platform.system(),
        "kicad_path": _probe_kicad() or None,
    }
    return status


def _capture_path() -> str:
    base = os.getcwd()
    os.makedirs(base, exist_ok=True)
    return os.path.join(base, f"gui_screen_{int(time.time())}.png")


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@tool_descriptor(async_execution=True)
async def gui_status() -> ToolChunk:
    """Report GUI automation backend readiness (OCR, pyautogui, GroundingDINO
    weights, KiCad install path). Call this first to choose a strategy.

    Returns:
        `ToolChunk`: JSON with ok / ocr / pyautogui / dino / kicad_path.
    """
    status = await asyncio.to_thread(_backend_status)
    return _tool_ok("GUI backend status", status)


@tool_descriptor(async_execution=True)
async def gui_screen_text(
    query: str = "",
    limit: int = 20,
) -> ToolChunk:
    """Capture the screen and return all recognized text with coordinates.

    Args:
        query (`str`): Optional substring — matches are ranked first.
        limit (`int`): Max candidates to return (1-40, default 20).

    Returns:
        `ToolChunk`: JSON with ok / candidates [{text, conf, box, center}]
            and screenshot_path (viewable with the view_image tool).
    """
    limit = max(1, min(int(limit), 40))
    path = _capture_path()

    def _run() -> dict[str, Any]:
        img = gui_vision.capture_full_screen(save_path=path)
        results = gui_vision._get_ocr().recognize(img)
        q = (query or "").strip().lower()
        cands = []
        for r in results:
            t = r["text"]
            if not t:
                continue
            x1, y1, x2, y2 = r["box"]
            cands.append(
                {
                    "text": t[:30],
                    "conf": round(r["conf"], 3),
                    "box": [x1, y1, x2, y2],
                    "center": [(x1 + x2) // 2, (y1 + y2) // 2],
                },
            )
        if q:
            cands.sort(key=lambda c: 0 if q in c["text"].lower() else 1)
        return {
            "candidates": cands[:limit],
            "total": len(cands),
            "screenshot_path": path,
        }

    data = await asyncio.to_thread(_run)
    if not data["candidates"]:
        return _tool_error(
            f"No text recognized on screen (query={query!r}). "
            f"Screenshot: {data['screenshot_path']}",
        )
    return _tool_ok(f"Recognized {data['total']} text blocks", data)


@tool_descriptor(async_execution=True)
async def gui_find(
    text: str = "",
    description: str = "",
    verify: bool = True,
) -> ToolChunk:
    """Locate a UI element (button/menu/label) on screen by its text or a
    description, returning its center coordinates for gui_click.

    Args:
        text (`str`): The exact-ish label of the element, e.g. "Schematic
            Editor", "确定", "New". Fuzzy substring matching against OCR text.
        description (`str`): Fallback visual description used when text OCR
            misses (e.g. "place symbol icon"). Requires GroundingDINO.
        verify (`bool`): Verify candidates with GroundingDINO ("a button")
            when weights are available (default True).

    Returns:
        `ToolChunk`: JSON with ok / text / center / box / score / verified,
            or ok=false with "error": "not found".
    """
    if not (text.strip() or description.strip()):
        return _tool_error("gui_find requires 'text' or 'description'")
    path = _capture_path()

    def _run() -> dict[str, Any]:
        img = gui_vision.capture_full_screen(save_path=path)
        return gui_vision.find_element(
            img,
            text=text.strip(),
            description=description.strip(),
            verify=bool(verify),
        )

    result = await asyncio.to_thread(_run)
    if not result.get("found"):
        return _tool_error(
            f"Element not found (text={text!r}, description={description!r}). "
            f"Screenshot: {path}",
        )
    payload = {
        "ok": True,
        "text": result.get("text"),
        "center": result.get("center"),
        "box": result.get("box"),
        "score": result.get("score", 0.0),
        "verified": result.get("verified", False),
        "screenshot_path": path,
    }
    if result.get("alternatives"):
        payload["alternatives"] = result["alternatives"]
    return _tool_ok(f"Found '{result.get('text')}' on screen", payload)


@tool_descriptor(async_execution=True)
async def gui_click(
    x: int = -1,
    y: int = -1,
    text: str = "",
    button: str = "left",
    double: bool = False,
) -> ToolChunk:
    """Click a screen coordinate, or first locate a text label then click it.

    Args:
        x (`int`): Screen X. Use -1 to locate by *text* instead.
        y (`int`): Screen Y. Use -1 to locate by *text* instead.
        text (`str`): UI label to find+click, e.g. "KiCad", "确定".
        button (`str`): "left" or "right".
        double (`bool`): Double-click (useful for launching apps).

    Returns:
        `ToolChunk`: JSON with ok / center (actually clicked coordinates).
    """
    if not (x >= 0 and y >= 0) and not text.strip():
        return _tool_error("gui_click requires (x, y) or a text label")
    path = _capture_path()

    async def _locate() -> tuple[int, int] | None:
        result = await gui_find(text=text)
        payload = json.loads(result.content[0].text)
        if not payload.get("ok"):
            return None
        cx, cy = payload["center"]
        return int(cx), int(cy)

    async def _run() -> ToolChunk:
        async with _ACTION_LOCK:
            if text.strip():
                pos = await _locate()
                if pos is None:
                    return _tool_error(
                        f"Element '{text}' not found on screen; nothing clicked",
                    )
                tx, ty = pos
            else:
                tx, ty = int(x), int(y)
            try:
                pg = _pyautogui()
                await asyncio.to_thread(
                    lambda: (pg.doubleClick(tx, ty) if double else pg.click(tx, ty)),
                )
            except Exception as exc:  # pragma: no cover - env dependent
                return _tool_error(f"gui_click failed: {exc!s}")
            return _tool_ok(
                f"{'double-' if double else ''}click {button} at ({tx}, {ty})",
                {"center": [tx, ty], "screenshot_path": path},
            )

    return await _run()


@tool_descriptor(async_execution=True)
async def gui_type(text: str = "") -> ToolChunk:
    """Type text into the currently focused input field.

    Args:
        text (`str`): Text to type (Unicode). For hotkeys use gui_press.

    Returns:
        `ToolChunk`: JSON with ok / chars.
    """
    if not text:
        return _tool_error("gui_type requires text")

    async def _run() -> ToolChunk:
        async with _ACTION_LOCK:
            try:
                pg = _pyautogui()
                await asyncio.to_thread(pg.write, text)
            except Exception as exc:  # pragma: no cover - env dependent
                return _tool_error(f"gui_type failed: {exc!s}")
            return _tool_ok(f"typed {len(text)} chars")

    return await _run()


@tool_descriptor(async_execution=True)
async def gui_press(keys: str = "ctrl+s") -> ToolChunk:
    """Press a key or hotkey combination (e.g. "enter", "ctrl+s", "a", "esc").

    Args:
        keys (`str`): Key name or "modifier+key" combo (pyautogui hotkey).

    Returns:
        `ToolChunk`: JSON with ok / keys.
    """
    if not keys.strip():
        return _tool_error("gui_press requires keys")

    async def _run() -> ToolChunk:
        async with _ACTION_LOCK:
            try:
                pg = _pyautogui()
                parts = [p.strip() for p in keys.split("+") if p.strip()]
                if len(parts) == 1:
                    await asyncio.to_thread(pg.press, parts[0])
                else:
                    await asyncio.to_thread(pg.hotkey, *parts)
            except Exception as exc:  # pragma: no cover - env dependent
                return _tool_error(f"gui_press failed: {exc!s}")
            return _tool_ok(f"pressed {keys}")

    return await _run()


@tool_descriptor(async_execution=True)
async def gui_scroll(
    clicks: int = 3,
    x: int = 0,
    y: int = 0,
) -> ToolChunk:
    """Scroll the mouse wheel (positive down, negative up) at a position.

    Args:
        clicks (`int`): Wheel notches (positive scrolls down).
        x (`int`): Screen X (0 = keep current position).
        y (`int`): Screen Y (0 = keep current position).

    Returns:
        `ToolChunk`: JSON with ok / clicks.
    """
    if not clicks:
        return _tool_error("gui_scroll requires non-zero clicks")

    async def _run() -> ToolChunk:
        async with _ACTION_LOCK:
            try:
                pg = _pyautogui()
                if x or y:
                    await asyncio.to_thread(pg.moveTo, int(x), int(y))
                await asyncio.to_thread(pg.scroll, int(clicks))
            except Exception as exc:  # pragma: no cover - env dependent
                return _tool_error(f"gui_scroll failed: {exc!s}")
            return _tool_ok(f"scrolled {clicks} notches")

    return await _run()
