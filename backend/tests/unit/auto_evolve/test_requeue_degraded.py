# -*- coding: utf-8 -*-
"""requeue_degraded 契约测试：裁判劣化时任务退回 pending，不烧队列。"""
import json
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))

from auto_evolve.engine.real_task_queue import RealTaskQueue


def test_requeue_degraded_returns_pending_not_failed(tmp_path, monkeypatch):
    q = tmp_path / "queue.jsonl"
    row = {
        "task_id": "RT-TEST-001", "status": "in_progress",
        "started_at": "2026-12-21T00:00:00Z", "started_ts": 1.0,
    }
    q.write_text(json.dumps(row) + "\n", encoding="utf-8")
    monkeypatch.setattr(RealTaskQueue, "path", classmethod(lambda cls: q))

    assert RealTaskQueue.requeue_degraded("RT-TEST-001", "JUDGE_DEGRADED:秒退") is True
    rows = [json.loads(x) for x in q.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(rows) == 1
    assert rows[0]["status"] == "pending"
    assert rows[0]["degraded_count"] == 1
    assert "started_ts" not in rows[0]
    assert "JUDGE_DEGRADED" in rows[0]["last_degraded_reason"]
    # 关键：绝不能是 failed（烧队列）
    assert rows[0]["status"] != "failed"


def test_requeue_degraded_increments_count(tmp_path, monkeypatch):
    q = tmp_path / "queue.jsonl"
    row = {"task_id": "RT-TEST-002", "status": "in_progress", "degraded_count": 3}
    q.write_text(json.dumps(row) + "\n", encoding="utf-8")
    monkeypatch.setattr(RealTaskQueue, "path", classmethod(lambda cls: q))
    RealTaskQueue.requeue_degraded("RT-TEST-002", "again")
    rows = [json.loads(x) for x in q.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert rows[0]["degraded_count"] == 4
