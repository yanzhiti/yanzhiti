# -*- coding: utf-8 -*-
"""Envelope 心跳轻量化与流式文本累积回归测试。

对照上游 QwenPaw #7244 / #7239：

1. 心跳只保活，不再重发整个可变 response 对象——否则 TaskTracker
   为断线重连保留的每条 SSE 事件会随空闲心跳累积出大量重复快照。
2. 流式 delta 以列表追加、block 结束时一次性 join，避免 O(n^2) 字符串拼接。
"""
# pylint: disable=protected-access,redefined-outer-name
import pytest

from yanzhiti.runtime.envelope import Envelope
from yanzhiti.schemas import (
    ContentType,
    Message,
    Role,
    RunStatus,
    TextContent,
)


def _make_text_event(evt_type_value, block_id, delta=""):
    from types import SimpleNamespace

    return SimpleNamespace(
        type=SimpleNamespace(value=evt_type_value),
        block_id=block_id,
        delta=delta,
    )


async def _feed_events(envelope, events):
    out = []
    for ev in events:
        async for obj in envelope.translate_event(ev):
            out.append(obj)
    return out


@pytest.mark.asyncio
async def test_heartbeat_does_not_repeat_accumulated_response():
    envelope = Envelope(session_id="session-with-large-output")
    large_output = "x" * (1024 * 1024)
    envelope._response.output.append(
        Message(
            role=Role.TOOL,
            status=RunStatus.Completed,
            content=[
                TextContent(
                    type=ContentType.TEXT,
                    text=large_output,
                ),
            ],
        ),
    )

    events = [event async for event in envelope.heartbeat()]

    assert len(events) == 1
    heartbeat = events[0]
    assert heartbeat.object == "message"
    assert heartbeat.type == "heartbeat"
    assert large_output not in heartbeat.model_dump_json()
    assert len(heartbeat.model_dump_json()) < 256


@pytest.mark.asyncio
async def test_heartbeat_keeps_accumulated_response_unchanged():
    envelope = Envelope(session_id="session")
    message = Message(
        role=Role.ASSISTANT,
        status=RunStatus.Completed,
        content=[TextContent(type=ContentType.TEXT, text="finished")],
    )
    envelope._response.output.append(message)

    _ = [event async for event in envelope.heartbeat()]

    assert envelope._response.output == [message]


@pytest.mark.asyncio
async def test_text_block_end_emits_joined_final_text():
    envelope = Envelope(session_id="sess-text")
    deltas = ["你好", "，", "世" * 100, "界"]

    await _feed_events(
        envelope,
        [_make_text_event("TEXT_BLOCK_START", "b1")]
        + [_make_text_event("TEXT_BLOCK_DELTA", "b1", d) for d in deltas]
        + [_make_text_event("TEXT_BLOCK_END", "b1")],
    )

    expected = "".join(deltas)
    finals = [
        obj
        for obj in envelope._completed_message.content
        if getattr(obj, "delta", True) is False
    ]
    assert finals, "TEXT_BLOCK_END 应产出非增量最终文本"
    assert finals[-1].text == expected
    assert envelope.collect_partial_text() == expected


@pytest.mark.asyncio
async def test_collect_partial_text_covers_completed_and_inprogress_blocks():
    envelope = Envelope(session_id="sess-mixed")

    await _feed_events(
        envelope,
        [
            _make_text_event("TEXT_BLOCK_START", "b0"),
            _make_text_event("TEXT_BLOCK_DELTA", "b0", "first"),
            _make_text_event("TEXT_BLOCK_END", "b0"),
            _make_text_event("TEXT_BLOCK_START", "b1"),
            _make_text_event("TEXT_BLOCK_DELTA", "b1", "second"),
        ],
    )

    assert envelope.collect_partial_text() == "firstsecond"


@pytest.mark.asyncio
async def test_thinking_block_end_emits_joined_reasoning_text():
    envelope = Envelope(session_id="sess-think")
    deltas = ["思考", "中", "..."]

    events = await _feed_events(
        envelope,
        [_make_text_event("THINKING_BLOCK_START", "t1")]
        + [_make_text_event("THINKING_BLOCK_DELTA", "t1", d) for d in deltas]
        + [_make_text_event("THINKING_BLOCK_END", "t1")],
    )

    expected = "".join(deltas)
    completed = [e for e in events if getattr(e, "status", None) == RunStatus.Completed]
    assert completed, "THINKING_BLOCK_END 应产出 Completed 的 reasoning 消息"
    reasoning_msg = completed[-1]
    texts = [
        c.text
        for c in reasoning_msg.content
        if getattr(c, "type", None) == ContentType.TEXT
    ]
    assert texts[-1] == expected
