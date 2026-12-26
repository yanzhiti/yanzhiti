# -*- coding: utf-8 -*-
"""Unified failure detection for tool results.

Tool implementations in this repository do not agree on how to signal a
failure: some return ``ToolResultState.ERROR`` chunks, while others keep a
successful state and embed ``Error: ...`` / ``{"ok": false}`` in the text
payload.  Downstream observers (tool health, task outcome, experience
records) therefore disagree about whether a call actually failed, and a
failing tool can be silently recorded as a success.

This module is the single source of truth.  The design mirrors
YANZHITIDESK10's ``errorResult`` constructor and structured soft-failure
signals: detect once, log once, propagate the same verdict everywhere.
"""
from __future__ import annotations

import json
from typing import Any

from ..message._block import TextBlock, ToolResultState

__all__ = [
    "is_failed_tool_result",
    "normalize_tool_result_state",
    "describe_tool_failure",
]

# Mirrors yanzhiti.agents.tools.run_tool_batch._ERROR_PREFIXES plus the two
# explicit error chunks emitted by yanzhiticore.tool._toolkit.Toolkit.call_tool.
_ERROR_PREFIXES = (
    "error:",  # "Error: ..." / "ERROR: ..."
    "command failed ",  # shell non-zero exit code
    "toolnotfounderror:",
    "toolgroupinactiveerror:",
)

_FAILURE_STATES = {
    ToolResultState.ERROR,
    ToolResultState.DENIED,
    ToolResultState.INTERRUPTED,
}


def _first_text(output: Any) -> str:
    """Return the first text payload of a tool result, if any."""
    if isinstance(output, str):
        return output
    if isinstance(output, (list, tuple)):
        for block in output:
            if isinstance(block, TextBlock):
                return block.text or ""
            if isinstance(block, dict) and block.get("type") == "text":
                return str(block.get("text") or "")
    return ""


def _is_error_payload(text: str) -> bool:
    """Detect textual / structured error signals without scanning whole logs."""
    stripped = text.lstrip()
    # Some tools prepend a <system-reminder> wrapper before the real payload.
    if stripped.startswith("<system-reminder>"):
        end = stripped.find("</system-reminder>")
        stripped = (
            stripped[end + len("</system-reminder>") :].lstrip()
            if end >= 0
            else ""
        )
    lowered = stripped.lower()
    if any(lowered.startswith(prefix) for prefix in _ERROR_PREFIXES):
        return True
    if lowered.startswith(("{", "[")):
        try:
            payload = json.loads(stripped)
        except (ValueError, TypeError):
            return False
        if isinstance(payload, dict):
            if payload.get("ok") is False:
                return True
            if payload.get("error"):
                return True
            details = payload.get("details")
            if isinstance(details, dict) and (
                details.get("error") or details.get("isError")
            ):
                return True
            # Structured soft-failure signal (DESK10 agent-tools.ts equivalent).
            if payload.get("verificationFailed") is True:
                return True
    return False


def _coerce_state(state: Any) -> ToolResultState:
    value = str(getattr(state, "value", state) or "").lower()
    try:
        return ToolResultState(value)
    except ValueError:
        return ToolResultState.SUCCESS


def is_failed_tool_result(state: Any, output: Any = None) -> bool:
    """True when *state* or *output* indicates a failed tool call."""
    state_str = str(getattr(state, "value", state) or "").lower()
    if any(token in state_str for token in ("error", "denied", "interrupted")):
        return True
    return _is_error_payload(_first_text(output))


def normalize_tool_result_state(
    state: Any,
    output: Any = None,
) -> ToolResultState:
    """Upgrade a misleading SUCCESS/RUNNING state to ERROR when output says failure.

    DENIED/INTERRUPTED are kept as-is: they carry more precise semantics than
    a generic ERROR and downstream code already treats them as failures.
    """
    normalized = state if isinstance(state, ToolResultState) else _coerce_state(state)
    if normalized in _FAILURE_STATES:
        return normalized
    if is_failed_tool_result(state, output):
        return ToolResultState.ERROR
    return normalized


def describe_tool_failure(tool_name: str, state: Any, output: Any) -> str:
    """Short, log-safe description of a failed tool result."""
    text = _first_text(output).replace("\n", " ")[:300]
    return f"tool={tool_name} state={state} output={text!r}"
