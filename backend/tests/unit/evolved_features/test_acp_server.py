# -*- coding: utf-8 -*-
"""ACP 最小服务端契约测试（全离线：EchoAgent / FakeAgent，不调用任何模型）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from yanzhiti.acp import (
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    ERR_PARSE,
    AcpServer,
    SUPPORTED_METHODS,
)
from yanzhiti.acp.adapters import EchoAgent, ReactAgentAdapter

DOC = Path(__file__).resolve().parents[3] / "docs" / "acp.md"


class BoomAgent:
    def stream(self, prompt: str):
        raise RuntimeError("provider exploded")
        yield ""  # pragma: no cover


def _server(agent=None) -> AcpServer:
    return AcpServer(lambda: ReactAgentAdapter(agent or EchoAgent(chunk_size=3)))


def _init(server):
    return server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})


def _new(server, cwd="."):
    frames = server.handle({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": cwd}})
    return frames[0]["result"]["sessionId"]


def _prompt(server, session_id, text="hello", msg_id=3):
    return server.handle({
        "jsonrpc": "2.0", "id": msg_id, "method": "session/prompt",
        "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": text}]},
    })


def test_initialize_returns_protocol_and_capabilities():
    frames = _init(_server())
    assert len(frames) == 1
    result = frames[0]["result"]
    assert result["protocolVersion"] == 1
    assert result["agentCapabilities"]["promptCapabilities"] == {
        "image": False, "audio": False, "embeddedContext": False,
    }
    assert result["serverInfo"]["name"]


def test_unknown_method_returns_method_not_found():
    frames = _server().handle({"jsonrpc": "2.0", "id": 9, "method": "session/load", "params": {}})
    assert frames[0]["error"]["code"] == ERR_METHOD_NOT_FOUND
    assert frames[0]["error"]["data"]["method"] == "session/load"


def test_prompt_unknown_session_returns_invalid_params():
    frames = _prompt(_server(), "sess_missing")
    err = frames[0]["error"]
    assert err["code"] == ERR_INVALID_PARAMS
    assert err["data"]["sessionId"] == "sess_missing"


def test_prompt_streams_chunks_then_end_turn():
    server = _server()
    session_id = _new(server)
    frames = _prompt(server, session_id, "abcdef")

    updates = [f for f in frames if f.get("method") == "session/update"]
    finals = [f for f in frames if "result" in f]
    assert updates, "必须产出流式分片"
    assert all(f["params"]["update"]["sessionUpdate"] == "agent_message_chunk" for f in updates)
    assert all(f["params"]["sessionId"] == session_id for f in updates)
    text = "".join(f["params"]["update"]["content"]["text"] for f in updates)
    assert text == "echo:abcdef"
    assert finals[-1]["result"]["stopReason"] == "end_turn"
    assert len(updates) >= 2, "分片必须真流式（不止一片）"


def test_cancel_then_prompt_returns_cancelled_without_chunks():
    server = _server()
    session_id = _new(server)
    server.handle({"jsonrpc": "2.0", "id": 4, "method": "session/cancel", "params": {"sessionId": session_id}})
    frames = _prompt(server, session_id)
    assert [f for f in frames if f.get("method") == "session/update"] == []
    assert frames[-1]["result"]["stopReason"] == "cancelled"


def test_invalid_json_returns_parse_error_with_null_id():
    frames = _server().handle_line("{not json")
    assert frames[0]["id"] is None
    assert frames[0]["error"]["code"] == ERR_PARSE


def test_two_sessions_are_independent():
    server = _server()
    s1, s2 = _new(server, "/tmp/a"), _new(server, "/tmp/b")
    assert s1 != s2

    server.handle({"jsonrpc": "2.0", "id": 5, "method": "session/cancel", "params": {"sessionId": s1}})
    f1 = _prompt(server, s1, "one")
    f2 = _prompt(server, s2, "two", msg_id=6)

    assert f1[-1]["result"]["stopReason"] == "cancelled"
    assert f2[-1]["result"]["stopReason"] == "end_turn"
    text2 = "".join(f["params"]["update"]["content"]["text"]
                    for f in f2 if f.get("method") == "session/update")
    assert text2 == "echo:two"


def test_agent_failure_maps_to_internal_error():
    server = _server(agent=BoomAgent())
    session_id = _new(server)
    frames = _prompt(server, session_id)
    assert frames[0]["error"]["code"] == -32603
    assert "agent failed" in frames[0]["error"]["data"]["detail"]


def test_invalid_params_shape_returns_invalid_params():
    frames = _server().handle({"jsonrpc": "2.0", "id": 7, "method": "session/new", "params": "oops"})
    assert frames[0]["error"]["code"] == ERR_INVALID_PARAMS


def test_notification_gets_no_response():
    server = _server()
    session_id = _new(server)
    frames = server.handle({
        "jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session_id},
    })
    assert frames == []


def test_documented_methods_match_implementation():
    assert set(SUPPORTED_METHODS) == {
        "initialize", "session/new", "session/prompt", "session/cancel",
    }
    assert DOC.is_file(), f"missing doc: {DOC}"
    doc = DOC.read_text(encoding="utf-8")
    for method in SUPPORTED_METHODS:
        assert method in doc, f"{method} 未写入 docs/acp.md"


def test_doc_example_uses_supported_methods_only():
    doc = DOC.read_text(encoding="utf-8")
    methods = set()
    for line in doc.splitlines():
        line = line.strip()
        if line.startswith("{") and '"method"' in line and '"id"' in line:
            try:
                methods.add(json.loads(line)["method"])
            except (ValueError, KeyError):
                continue
    assert methods, "docs/acp.md 必须含可直接复制的 JSON 示例"
    assert methods.issubset(set(SUPPORTED_METHODS))
