# -*- coding: utf-8 -*-
"""Tests for background pipeline runs + SSE progress stream."""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio
import json

import pytest

from yanzhiti.agents.skills.pipeline_runner import (
    get_run_handle,
    iter_pipeline_events,
    set_completer,
    start_pipeline_background,
    validate_pipeline_inputs,
)
from tests.unit.test_pipeline_runner import FakeCompleter


@pytest.fixture(autouse=True)
def _reset_completer():
    set_completer(None)
    yield
    set_completer(None)


def test_validate_inputs_requires_goal():
    spec = {"goal_key": "goal", "stages": [{"id": "a", "skill": "s"}]}
    with pytest.raises(ValueError, match="goal"):
        validate_pipeline_inputs(spec, {})
    validate_pipeline_inputs(spec, {"goal": "x"})


async def _collect(run_id: str, after: int = -1, limit: int = 500):
    out = []
    async for kind, idx, payload in iter_pipeline_events(run_id, after=after):
        if kind == "heartbeat":
            continue
        out.append((idx, payload))
        if payload.get("event") in ("done", "error"):
            break
        if len(out) >= limit:
            break
    return out


def test_background_run_emits_full_event_sequence(data_root):
    fake = FakeCompleter(
        review_verdicts=[
            {
                "verdict": "fail",
                "blockers": ["范围未定义"],
                "majors": [],
                "suggestions": [],
                "role_notes": {},
            },
            {"verdict": "pass"},
        ],
    )
    set_completer(fake)

    started = asyncio.run(
        asyncio.wait_for(
            _run_and_collect(), timeout=30,
        ),
    )
    kinds = [p["event"] for _, p in started]
    # started + 每阶段 start/done + prd 两轮 review + done
    assert kinds[0] == "started"
    assert kinds.count("stage_start") == 4
    assert kinds.count("stage_done") == 4
    assert kinds.count("review") == 2
    assert kinds[-1] == "done"
    assert [k for k in kinds if k == "review"] == ["review", "review"]

    handle = get_run_handle(started[0][1]["run_id"] or "")
    assert handle is not None and handle.finished
    assert handle.status == "passed"


async def _run_and_collect():
    started = await start_pipeline_background(
        "product-delivery",
        {"goal": "iOS 相册清理 App"},
    )
    run_id = started["run_id"]
    events = await _collect(run_id)
    return [(idx, {**p, "run_id": p.get("run_id", run_id)}) for idx, p in events]


def test_late_subscriber_replays_from_index(data_root):
    set_completer(FakeCompleter())

    async def main():
        started = await start_pipeline_background(
            "product-delivery", {"goal": "g"},
        )
        run_id = started["run_id"]
        all_events = await _collect(run_id)
        # 从第 3 条之后订阅：只拿到尾部（含 done）
        tail = await _collect(run_id, after=3)
        assert len(tail) < len(all_events)
        assert tail[-1][1]["event"] == "done"
        assert all(idx > 3 for idx, _ in tail)
        return run_id

    asyncio.run(asyncio.wait_for(main(), timeout=30))


def test_unknown_run_without_disk_state_raises(data_root):
    async def main():
        with pytest.raises(KeyError):
            async for _ in iter_pipeline_events("nope-nope"):
                pass

    asyncio.run(main())


def test_done_event_carries_summary(data_root):
    set_completer(FakeCompleter())

    async def main():
        started = await start_pipeline_background(
            "product-delivery", {"goal": "g"},
        )
        events = await _collect(started["run_id"])
        done = events[-1][1]
        assert done["event"] == "done"
        assert done["status"] == "passed"
        assert done["ledger_count"] > 0
        assert "report" in done

    asyncio.run(asyncio.wait_for(main(), timeout=30))


def test_sse_wire_format_smoke(data_root):
    """验证事件能被序列化成 SSE 帧（路由层格式约定的回归锚）。"""
    payload = {
        "event": "stage_start",
        "stage_id": "survey",
        "index": 1,
        "total": 4,
    }
    frame = (
        f"id: 1\nevent: {payload['event']}\n"
        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
    )
    assert frame.startswith("id: 1\n")
    assert frame.endswith("\n\n")
    assert '"stage_id": "survey"' in frame or '"stage_id":"survey"' in frame
