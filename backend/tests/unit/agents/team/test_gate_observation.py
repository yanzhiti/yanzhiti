# -*- coding: utf-8 -*-
"""P3 观察期：门控行为采集与汇报（``gate_observation.py``）单元测试。

这些测试把"观察期"从一句授权变成**可执行的验收规格**：

- sink 写盘是行级原子的、且永不抛异常（观测是旁路）。
- :func:`compose_event` 把裁决 + 候选 playbook 正确映射成千问的五元组。
- :func:`summarize_observations` 精确回答千问的三个问题
  （灰色地带拦截 / 误拦回溯 / 冷启动警示是否可操作）。
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass

import pytest

from yanzhiti.agents.team.gate_observation import (
    GateObservationSink,
    compose_event,
    summarize_observations,
)


@dataclass
class _FakeVerdict:
    status: str = "healthy"
    allow: bool = True
    reason: str = ""
    offenders: tuple[str, ...] = ()


def _metrics(
    *,
    min_reliability=0.9,
    any_polluted=False,
    silent_count=0,
    n_reports=1,
    threshold=0.30,
):
    return {
        "min_reliability": min_reliability,
        "any_polluted": any_polluted,
        "silent_count": silent_count,
        "n_reports": n_reports,
        "threshold": threshold,
    }


# ──────────────────────────────────────────────────────────────────
# 1. sink
# ──────────────────────────────────────────────────────────────────


class TestGateObservationSink:
    def test_writes_one_json_line_per_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/obs.jsonl"
            sink = GateObservationSink(path)
            sink.record({"a": 1})
            sink.record({"b": 2})
            with open(path, encoding="utf-8") as fh:
                lines = [ln for ln in fh.read().splitlines() if ln.strip()]
            assert len(lines) == 2
            assert json.loads(lines[0]) == {"a": 1}

    def test_record_never_raises_on_bad_path(self):
        # 只读目录下的写盘失败必须被吞，不能冒泡到提示注入主流程
        sink = GateObservationSink("/nonexistent_dir_xyz/obs.jsonl")
        sink.record({"x": 1})  # 不应抛

    def test_json_roundtrip_preserves_unicode(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/obs.jsonl"
            sink = GateObservationSink(path)
            sink.record({"note": "下游通道不可信 → 冷启动"})
            with open(path, encoding="utf-8") as fh:
                assert json.loads(fh.read().strip())["note"] == "下游通道不可信 → 冷启动"


# ──────────────────────────────────────────────────────────────────
# 2. compose_event（五元组合成）
# ──────────────────────────────────────────────────────────────────


class TestComposeEvent:
    def test_metrics_none_returns_no_signal_event(self):
        """无信号（verdict 存在但 metrics=None）→ 记一条 no_signal 事件（证明管道活着）。"""
        ev = compose_event(verdict=_FakeVerdict(), metrics=None, playbook_id="x")
        assert ev is not None
        assert ev["action_taken"] == "no_signal"
        assert ev["reliability"] is None
        assert ev["n_reports"] == 0

    def test_verdict_none_returns_none(self):
        """verdict 本身为 None（门控未解析）→ 仍不写事件。"""
        assert compose_event(verdict=None, metrics=None, playbook_id="x") is None

    def test_block_maps_to_block(self):
        ev = compose_event(
            verdict=_FakeVerdict(status="unhealthy", allow=False, reason="r"),
            metrics=_metrics(min_reliability=0.2),
            playbook_id="pb1",
        )
        assert ev["action_taken"] == "block"
        assert ev["reliability"] == 0.2
        assert ev["playbook_id"] == "pb1"

    def test_degraded_maps_to_allow_with_warning(self):
        ev = compose_event(
            verdict=_FakeVerdict(status="degraded", allow=True, reason="cold"),
            metrics=_metrics(min_reliability=0.9, silent_count=1),
            playbook_id="",
        )
        assert ev["action_taken"] == "allow_with_warning"
        assert ev["available"] is False

    def test_healthy_maps_to_allow(self):
        ev = compose_event(
            verdict=_FakeVerdict(status="healthy", allow=True),
            metrics=_metrics(min_reliability=0.9),
            playbook_id="pb9",
        )
        assert ev["action_taken"] == "allow"
        assert ev["available"] is True


# ──────────────────────────────────────────────────────────────────
# 3. summarize_observations（回答千问三问）
# ──────────────────────────────────────────────────────────────────


def _write_events(path: str, events: list[dict]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps(e, ensure_ascii=False) + "\n")


class TestSummarizeObservations:
    def _sample_events(self):
        return [
            # Q1 灰色地带：reliability=0.30 落在 [0.25, 0.35]
            {
                "ts": "t1",
                "reliability": 0.30,
                "proxy_polluted": False,
                "available": True,
                "playbook_id": "pb_gray",
                "action_taken": "block",
                "status": "unhealthy",
                "offenders": ["a"],
                "note": "reliability 0.30 below threshold 0.30",
                "silent_members": 0,
            },
            # 明确衰减（非灰色地带）
            {
                "ts": "t2",
                "reliability": 0.10,
                "proxy_polluted": False,
                "available": True,
                "playbook_id": "pb_clear",
                "action_taken": "block",
                "status": "unhealthy",
                "offenders": ["a"],
                "note": "reliability 0.10 below",
                "silent_members": 0,
            },
            # 健康放行
            {
                "ts": "t3",
                "reliability": 0.9,
                "proxy_polluted": False,
                "available": True,
                "playbook_id": "pb_ok",
                "action_taken": "allow",
                "status": "healthy",
                "offenders": [],
                "note": "",
                "silent_members": 0,
            },
            # 冷启动放行+警示（有可操作提示）
            {
                "ts": "t4",
                "reliability": None,
                "proxy_polluted": False,
                "available": False,
                "playbook_id": "",
                "action_taken": "allow_with_warning",
                "status": "degraded",
                "offenders": ["b"],
                "note": "下游暂无可用读数（冷启动）",
                "silent_members": 1,
            },
            # 冷启动放行+警示（无 note，不可操作）
            {
                "ts": "t5",
                "reliability": None,
                "proxy_polluted": False,
                "available": False,
                "playbook_id": "",
                "action_taken": "allow_with_warning",
                "status": "degraded",
                "offenders": ["c"],
                "note": "",
                "silent_members": 1,
            },
        ]

    def test_summarize_answers_three_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/obs.jsonl"
            _write_events(path, self._sample_events())
            s = summarize_observations(path)

            # 总览
            assert s["total"] == 5
            assert s["by_action"]["block"] == 2
            assert s["by_action"]["allow"] == 1
            assert s["by_action"]["allow_with_warning"] == 2

            # Q1：灰色地带拦截次数 = 1（仅 reliability=0.30 那条）
            assert s["gray_zone"]["count"] == 1
            assert s["gray_zone"]["events"][0]["playbook_id"] == "pb_gray"

            # Q2：误拦回溯候选 = 2（两条 block 都记录了 playbook_id）
            assert len(s["overblock_candidates"]) == 2

            # Q3：冷启动放行 2 次，其中 1 次产生可操作提示
            assert s["degraded_warnings"]["count"] == 2
            assert s["degraded_warnings"]["actionable"] == 1

    def test_summarize_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = f"{tmp}/empty.jsonl"
            open(path, "w", encoding="utf-8").close()
            s = summarize_observations(path)
            assert s["total"] == 0
            assert s["gray_zone"]["count"] == 0
            assert s["overblock_candidates"] == []
