# -*- coding: utf-8 -*-
"""Unit tests for the console chat error SSE envelope.

When the console chat ``event_generator`` raises, it must yield an SSE
``data:`` frame whose payload is a proper response envelope —
``{"object": "response", "status": "failed", "error": {"code": ..., "message": ...}}``.

The legacy ``{"error": "<string>"}`` shape left ``data.code`` undefined,
so the frontend ``@agentscope-ai/chat`` ``IAgentScopeRuntimeError`` fell
back to the generic "Answers have stopped" title and the real error info
was lost (see ``envelope.py`` line ~769-772). These tests pin the shape.
"""
from __future__ import annotations

import json

from yanzhiti.app.routers.console import _build_error_envelope_sse


def test_error_envelope_is_valid_sse_data_frame() -> None:
    sse = _build_error_envelope_sse("STREAM_ERROR", "boom")

    assert sse.startswith("data: ")
    assert sse.endswith("\n\n")
    payload = json.loads(sse[len("data: ") :].rstrip("\n"))
    assert payload["object"] == "response"
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == "STREAM_ERROR"
    assert payload["error"]["message"] == "boom"


def test_error_envelope_message_defaults_when_empty() -> None:
    """An empty message must not produce an empty ``error.message`` —
    the frontend would then show a blank error body.
    """
    sse = _build_error_envelope_sse("STREAM_ERROR", "")
    payload = json.loads(sse[len("data: ") :].rstrip("\n"))
    assert payload["error"]["code"] == "STREAM_ERROR"
    assert payload["error"]["message"]  # non-empty
    assert payload["error"]["message"] == "STREAM_ERROR"


def test_error_envelope_preserves_unicode_message() -> None:
    sse = _build_error_envelope_sse("RUNTIME_ERROR", "内部错误：连接超时")
    payload = json.loads(sse[len("data: ") :].rstrip("\n"))
    assert payload["error"]["message"] == "内部错误：连接超时"
