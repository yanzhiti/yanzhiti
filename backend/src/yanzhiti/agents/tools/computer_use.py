# -*- coding: utf-8 -*-
"""Computer-use: OS-level GUI automation actions (click / type / scroll).

Extends the existing screenshot capture (``desktop_screenshot`` /
``capture_screen_context``) with *actions* so the agent can actually operate
the desktop — the "computer-use" capability that QwenPaw v2.1.0 advertises.

Platform strategy
-----------------
* **macOS**: prefers System Events AppleScript for robust, accessibility-aware
  clicks (by element description) and falls back to coordinate clicks.
* **Windows / Linux**: uses ``pyautogui`` when available (lazy import; if the
  dependency is missing the tool returns a clear error instead of crashing).

All actions require the ``computer_use`` sandbox capability so they cannot fire
unattended without explicit user authorization.
"""
from __future__ import annotations

import asyncio
import json
import platform
from typing import Dict, Any

from yanzhiticore.tool import ToolChunk
from ...runtime.tool_registry import tool_descriptor

_IMPORT_ERR = None


def _tool_ok(message: str, extra: Dict[str, Any] | None = None) -> ToolChunk:
    payload: Dict[str, Any] = {"ok": True, "message": message}
    if extra:
        payload.update(extra)
    return ToolChunk(json.dumps(payload, ensure_ascii=False))


def _tool_error(msg: str) -> ToolChunk:
    return ToolChunk(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))


def _pyautogui():
    global _IMPORT_ERR
    if _IMPORT_ERR is not None:
        raise _IMPORT_ERR
    try:
        import pyautogui  # type: ignore

        pyautogui.FAILSAFE = True
        return pyautogui
    except Exception as exc:  # pragma: no cover - depends on env
        _IMPORT_ERR = exc
        raise


# --------------------------------------------------------------------------
# macOS AppleScript helpers
# --------------------------------------------------------------------------
async def _macos_click_element(description: str) -> bool:
    script = (
        'tell application "System Events"\n'
        "  set frontApp to name of first application process "
        "whose frontmost is true\n"
        "  tell process frontApp\n"
        "    repeat with e in UI elements of (windows)\n"
        "      try\n"
        '        if description of e contains "%s" then\n'
        "          click e\n"
        "          return true\n"
        "        end if\n"
        "      end try\n"
        "    end repeat\n"
        "  end tell\n"
        "end tell\n"
        'return false' % description.replace('"', '\\"')
    )
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", script,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
    return "true" in out.decode("utf-8", "replace").lower()


async def _macos_type_text(text: str) -> None:
    script = (
        'tell application "System Events" to keystroke "%s"'
        % text.replace('"', '\\"').replace("\\", "\\\\")
    )
    proc = await asyncio.create_subprocess_exec(
        "osascript", "-e", script,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    await asyncio.wait_for(proc.communicate(), timeout=15)


# --------------------------------------------------------------------------
# Public tools
# --------------------------------------------------------------------------
@tool_descriptor(requires_sandbox=("computer_use",), async_execution=True)
async def computer_click(
    x: int = 0,
    y: int = 0,
    element_description: str = "",
) -> ToolChunk:
    """Click at screen coordinates, or click a UI element by description.

    Args:
        x (`int`): Screen X coordinate (ignored if element_description given on macOS).
        y (`int`): Screen Y coordinate (ignored if element_description given on macOS).
        element_description (`str`): On macOS, accessibility description of the
            UI element to click (e.g. "Submit", "搜索"). Preferred over coords.

    Returns:
        `ToolChunk`: JSON with ok/message/error.
    """
    system = platform.system()
    if system == "Darwin" and element_description:
        ok = await _macos_click_element(element_description)
        if ok:
            return _tool_ok(f"clicked element '{element_description}' (macOS a11y)")
        return _tool_error(f"macOS element '{element_description}' not found")
    try:
        pg = _pyautogui()
    except Exception as exc:
        return _tool_error(f"pyautogui unavailable: {exc}")
    pg.click(x, y)
    return _tool_ok(f"clicked at ({x}, {y})")


@tool_descriptor(requires_sandbox=("computer_use",), async_execution=True)
async def computer_type(text: str = "") -> ToolChunk:
    """Type text into the currently focused UI element.

    Args:
        text (`str`): Text to type.

    Returns:
        `ToolChunk`: JSON with ok/message/error.
    """
    if not text:
        return _tool_error("empty text")
    system = platform.system()
    if system == "Darwin":
        await _macos_type_text(text)
        return _tool_ok(f"typed {len(text)} chars (macOS)")
    try:
        pg = _pyautogui()
    except Exception as exc:
        return _tool_error(f"pyautogui unavailable: {exc}")
    pg.write(text)
    return _tool_ok(f"typed {len(text)} chars")


@tool_descriptor(requires_sandbox=("computer_use",), async_execution=True)
async def computer_scroll(
    clicks: int = 3,
    x: int = 0,
    y: int = 0,
) -> ToolChunk:
    """Scroll the mouse wheel at an optional position.

    Args:
        clicks (`int`): Positive scrolls down, negative scrolls up.
        x (`int`): Screen X (0 = current position).
        y (`int`): Screen Y (0 = current position).

    Returns:
        `ToolChunk`: JSON with ok/message/error.
    """
    try:
        pg = _pyautogui()
    except Exception as exc:
        return _tool_error(f"pyautogui unavailable: {exc}")
    if x or y:
        pg.moveTo(x, y)
    pg.scroll(clicks)
    return _tool_ok(f"scrolled {clicks} clicks")
