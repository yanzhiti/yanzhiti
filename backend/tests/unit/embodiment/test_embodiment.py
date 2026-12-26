# -*- coding: utf-8 -*-
"""Tests for yanzhiti.embodiment (scene memory, perception, watcher)."""

# pylint: disable=redefined-outer-name,protected-access

import asyncio

import numpy as np
import pytest

from yanzhiti.embodiment import scene_memory
from yanzhiti.embodiment.perception import (
    capture_frame,
    diff_score,
    save_frame_jpeg,
    to_diff_key,
)
from yanzhiti.embodiment.watcher import EmbodimentWatcher, WatchConfig


@pytest.fixture(autouse=True)
def _mem_dir(tmp_path, monkeypatch):
    scene_memory.set_memory_dir(tmp_path / "mem")
    yield
    scene_memory.set_memory_dir(None)


@pytest.fixture(autouse=True)
def _fresh_watcher():
    EmbodimentWatcher._instance = None
    yield
    EmbodimentWatcher._instance = None


def _frame(value: int = 40) -> np.ndarray:
    return np.full((240, 320, 3), value, dtype=np.uint8)


class TestPerception:
    def test_diff_score_identical_zero(self):
        a = to_diff_key(_frame(50))
        assert diff_score(a, a) == 0.0

    def test_diff_score_detects_change(self):
        a = to_diff_key(_frame(40))
        b = to_diff_key(_frame(120))
        assert diff_score(a, b) > 50.0

    def test_diff_score_none_safe(self):
        assert diff_score(None, to_diff_key(_frame())) == 0.0

    def test_to_diff_key_shape(self):
        key = to_diff_key(_frame())
        assert key.shape == (240, 320)
        assert key.ndim == 2

    def test_save_frame_jpeg(self, tmp_path):
        out = tmp_path / "f.jpg"
        assert save_frame_jpeg(_frame(), str(out)) is True
        assert out.exists() and out.stat().st_size > 100


class TestSceneMemory:
    def test_append_and_list(self):
        r1 = scene_memory.append_record(kind="scene", description="桌上有个杯子")
        r2 = scene_memory.append_record(kind="event", diff=25.5)
        rows = scene_memory.list_records(limit=10)
        assert len(rows) == 2
        assert rows[0]["ts"] >= rows[1]["ts"]
        assert {r["kind"] for r in rows} == {"scene", "event"}
        assert r1["description"] == "桌上有个杯子"
        assert r2["diff"] == 25.5

    def test_list_filter_by_kind(self):
        scene_memory.append_record(kind="scene")
        scene_memory.append_record(kind="event")
        rows = scene_memory.list_records(kind="event", limit=10)
        assert len(rows) == 1 and rows[0]["kind"] == "event"

    def test_search_keyword(self):
        scene_memory.append_record(kind="scene", description="白板上写着会议计划")
        scene_memory.append_record(kind="scene", description="空椅子")
        hits = scene_memory.search_records("会议", limit=10)
        assert len(hits) == 1 and "会议计划" in hits[0]["description"]
        assert scene_memory.search_records("不存在的东西") == []

    def test_update_record(self):
        rec = scene_memory.append_record(kind="event")
        ok = scene_memory.update_record(rec["ts"], description="有人走进来")
        assert ok is True
        rows = scene_memory.list_records(kind="event")
        assert rows[0]["description"] == "有人走进来"

    def test_stats(self):
        scene_memory.append_record(kind="scene")
        scene_memory.append_record(kind="event")
        stats = scene_memory.memory_stats()
        assert stats["total"] == 2
        assert stats["scenes"] == 1 and stats["events"] == 1

    def test_resolve_frame_path_rejects_traversal(self):
        assert scene_memory.resolve_frame_path("../secret.txt") is None
        assert scene_memory.resolve_frame_path("a/b.jpg") is None
        assert scene_memory.resolve_frame_path("missing.jpg") is None


class TestWatcher:
    def test_first_frame_never_event(self):
        w = EmbodimentWatcher()
        changed, score, key = w.detect_change(
            None,
            _frame(80),
            WatchConfig(),
            now=1000.0,
        )
        assert changed is False and score == 0.0 and key is not None

    def test_change_below_sensitivity_no_event(self):
        w = EmbodimentWatcher()
        k1 = to_diff_key(_frame(40))
        changed, _, _ = w.detect_change(
            k1,
            _frame(42),
            WatchConfig(sensitivity=10.0),
            now=1000.0,
        )
        assert changed is False

    def test_change_above_sensitivity_event(self, tmp_path):
        scene_memory.set_memory_dir(tmp_path / "mem2")
        w = EmbodimentWatcher()
        k1 = to_diff_key(_frame(40))
        record, key = None, None
        changed, score, key = w.detect_change(
            k1,
            _frame(160),
            WatchConfig(sensitivity=10.0),
            now=1000.0,
        )
        assert changed is True and score > 50
        record = w.emit_event(_frame(160), score, WatchConfig(), 1000.0)
        assert record["kind"] == "event"
        assert record["diff"] == score
        stored = scene_memory.list_records(kind="event", limit=5)[0]
        assert stored["ts"] == 1000.0

    def test_cooldown_blocks_repeat_event(self):
        w = EmbodimentWatcher()
        cfg = WatchConfig(sensitivity=5.0, cooldown=60.0)
        k1 = to_diff_key(_frame(40))
        w._last_event_ts = 1000.0
        changed, _, _ = w.detect_change(k1, _frame(160), cfg, now=1030.0)
        assert changed is False
        changed, _, _ = w.detect_change(k1, _frame(160), cfg, now=1061.0)
        assert changed is True

    def test_loop_emits_event_with_fake_capture(self, tmp_path):
        scene_memory.set_memory_dir(tmp_path / "mem3")

        async def _fake_describe(image_path):
            return "测试描述"

        async def _scenario():
            w = EmbodimentWatcher()
            w.capture_fn = lambda idx: (
                _frame(40) if w._stats.ticks < 1 else _frame(160)
            )
            w.describe_fn = _fake_describe
            w.start(WatchConfig(interval=0.05, sensitivity=5.0, describe=True))
            await asyncio.sleep(0.5)
            status = w.stop()
            return status

        status = asyncio.run(_scenario())
        assert status["ticks"] >= 2
        assert status["events"] >= 1
        assert status["last_event"]["description"] == "测试描述"

    def test_notify_appends_inbox_event(self, tmp_path, monkeypatch):
        scene_memory.set_memory_dir(tmp_path / "mem4")
        import yanzhiti.app.inbox_store as inbox_store

        calls = []

        async def _fake_append(**kw):
            calls.append(kw)
            return {"id": "evt"}

        monkeypatch.setattr(inbox_store, "append_event", _fake_append)

        async def _scenario():
            w = EmbodimentWatcher()
            w.capture_fn = lambda idx: (
                _frame(40) if w._stats.ticks < 1 else _frame(160)
            )
            w.start(WatchConfig(interval=0.05, sensitivity=5.0, notify=True))
            for _ in range(40):
                await asyncio.sleep(0.05)
                if calls:
                    break
            w.stop()

        asyncio.run(_scenario())
        assert calls, "notify should have appended an inbox event"
        assert calls[0]["source_type"] == "camera"
        assert calls[0]["event_type"] == "camera_change"

    def test_start_twice_rejected(self):
        async def _scenario():
            w = EmbodimentWatcher()
            w.capture_fn = lambda idx: _frame()
            w.start(WatchConfig(interval=0.05))
            with pytest.raises(RuntimeError):
                w.start(WatchConfig(interval=0.05))
            w.stop()

        asyncio.run(_scenario())


class TestCaptureFrameMissingCamera:
    def test_invalid_index_returns_none(self):
        # Index 99 should not exist on any dev machine.
        assert capture_frame(camera_index=99, warmup_frames=1) is None
