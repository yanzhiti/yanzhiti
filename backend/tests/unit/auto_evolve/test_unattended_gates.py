# -*- coding: utf-8 -*-
"""无人值守三道闸的契约测试（2026-12-19）。

1. 真实任务队列排空检测：队列文件存在且无可执行 pending → daemon 停车；
2. 429 冷却期内兜底不可用 → 不破冷却直试主端点（避免限流忙循环）；
3. 正常退出写 stopped 心跳，不 unlink（避免 safe-delete 批量确认）。
"""
from __future__ import annotations

import argparse
import json
import time

import pytest


class TestRealTaskQueueDrained:
    def _write(self, path, rows):
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )

    def test_no_queue_file_is_not_drained(self, tmp_path, monkeypatch):
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(tmp_path / "missing.jsonl"))
        assert RealTaskQueue.is_configured_and_drained() is False

    def test_all_terminal_tasks_are_drained(self, tmp_path, monkeypatch):
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        q = tmp_path / "queue.jsonl"
        self._write(q, [
            {"task_id": "A", "status": "failed", "whitelist_ok": True},
            {"task_id": "B", "status": "resolved", "whitelist_ok": True},
        ])
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        assert RealTaskQueue.is_configured_and_drained() is True

    def test_pending_whitelisted_task_blocks_parking(self, tmp_path, monkeypatch):
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        q = tmp_path / "queue.jsonl"
        self._write(q, [
            {"task_id": "A", "status": "failed", "whitelist_ok": True},
            {"task_id": "B", "status": "pending", "whitelist_ok": True},
        ])
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        assert RealTaskQueue.is_configured_and_drained() is False

    def test_unreachable_pending_is_drained(self, tmp_path, monkeypatch):
        """白名单未确认的 pending 永远取不到，不能让 daemon 空转等它。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        q = tmp_path / "queue.jsonl"
        self._write(q, [{"task_id": "A", "status": "pending", "whitelist_ok": False}])
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        assert RealTaskQueue.is_configured_and_drained() is True


class TestQueueParkingDecision:
    def test_park_when_drained_unless_opted_out(self):
        from auto_evolve.engine.rsi_daemon import _queue_park_enabled

        args = argparse.Namespace()
        assert _queue_park_enabled(True, args) is True
        assert _queue_park_enabled(False, args) is False
        args.allow_synthetic_on_empty_queue = True
        assert _queue_park_enabled(True, args) is False


class TestRateLimitedCooldownHonored:
    def _client(self, monkeypatch):
        from auto_evolve.engine import llm_rsi as mod
        from auto_evolve.engine.llm_rsi import LlmClient

        monkeypatch.setenv("YZT_LLM_FALLBACK_BASE_URL", "http://fb:1234/v1")
        monkeypatch.setenv("YZT_LLM_FALLBACK_MODEL", "fb-model")
        monkeypatch.setenv("YZT_LLM_FALLBACK_API_KEY", "")
        monkeypatch.setattr(mod, "_LLM_FAIL_SCOPES", {})
        c = LlmClient(base_url="http://main:1234/v1", model="main-model", api_key="")
        monkeypatch.setattr(c, "health_check", lambda: True)
        monkeypatch.setattr(c, "is_available", lambda *a, **k: False)
        return c

    def test_429_cooldown_does_not_break_to_main(self, monkeypatch):
        """429 冷却 + 兜底死 → 一次主端点请求都不发。"""
        c = self._client(monkeypatch)
        st = c._fail_state
        st["cooldown_until"] = time.time() + 300
        st["last_limit_hit"] = True

        calls = []

        def _fake_try_once(*args, **kwargs):
            calls.append(args[1])
            return "", False, True

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        assert c.chat([{"role": "user", "content": "hi"}]) == ""
        assert calls == [], "429 冷却必须真的退避，不得破冷却回主端点"

    def test_non_rate_limit_failure_keeps_legacy_retry(self, monkeypatch):
        """变异对照：非 429 失败仍保留原「兜底死→试主一次」行为。"""
        c = self._client(monkeypatch)
        st = c._fail_state
        st["cooldown_until"] = time.time() + 300
        st["last_limit_hit"] = False

        calls = []

        def _fake_try_once(*args, **kwargs):
            calls.append(args[1])
            return "main reply", True, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        assert c.chat([{"role": "user", "content": "hi"}]) == "main reply"
        assert calls == ["main-model"], "非限流失败保持原破冷却行为"


class TestHeartbeatStopped:
    def test_exit_writes_stopped_instead_of_unlink(self, tmp_path, monkeypatch):
        from auto_evolve.engine import rsi_daemon as mod

        hb = tmp_path / "rsi_heartbeat.json"
        hb.write_text(json.dumps({"status": "running"}), encoding="utf-8")
        monkeypatch.setattr(mod, "_HEARTBEAT_FILE", hb)
        mod._remove_heartbeat()

        assert hb.exists(), "不得删除心跳文件（safe-delete 批量确认）"
        assert json.loads(hb.read_text(encoding="utf-8"))["status"] == "stopped"


class TestStaleInProgressReclaim:
    """僵尸 in_progress 回收：停车闸不再被崩溃遗留任务永久卡住。"""

    def _write(self, path, rows):
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )

    def _queue(self, tmp_path, monkeypatch, rows):
        q = tmp_path / "queue.jsonl"
        self._write(q, rows)
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        return q

    def test_mark_in_progress_stamps_lease(self, tmp_path, monkeypatch):
        """生产唯一调用点 rsi_loop.py 走 mark_in_progress 必须打租赁时间戳。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        q = self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "pending", "whitelist_ok": True},
        ])
        assert RealTaskQueue.mark_in_progress("X") is True
        row = json.loads(q.read_text(encoding="utf-8").strip())
        assert row["status"] == "in_progress"
        assert row["started_at"]
        assert abs(time.time() - float(row["started_ts"])) < 30

    def test_stale_in_progress_reclaimed_and_unblocks_parking(self, tmp_path, monkeypatch):
        """超时 in_progress → pending，且停车闸随之识别为未排空。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "in_progress", "whitelist_ok": True,
             "started_ts": time.time() - 7200},
        ])
        assert RealTaskQueue.is_configured_and_drained() is True  # 回收前会误停车
        assert RealTaskQueue.reclaim_stale_in_progress(3600) == ["X"]
        assert RealTaskQueue.is_configured_and_drained() is False
        row = RealTaskQueue.load_all()[0]
        assert row["status"] == "pending"
        assert row["reclaim_count"] == 1
        assert row["reclaimed_at"]

    def test_fresh_in_progress_is_not_reclaimed(self, tmp_path, monkeypatch):
        """活跃任务不得被误伤（墙钟阈值内保持 in_progress）。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "in_progress", "whitelist_ok": True,
             "started_ts": time.time() - 10},
        ])
        assert RealTaskQueue.reclaim_stale_in_progress(3600) == []
        assert RealTaskQueue.load_all()[0]["status"] == "in_progress"

    def test_legacy_in_progress_without_stamp_is_reclaimed(self, tmp_path, monkeypatch):
        """旧版本崩溃遗留的无时间戳行必须可回收，否则永远卡死。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "in_progress", "whitelist_ok": True},
        ])
        assert RealTaskQueue.reclaim_stale_in_progress(3600) == ["X"]

    def test_env_lease_override(self, tmp_path, monkeypatch):
        """未显式传阈值时读环境变量，便于不重启改阈值。"""
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        monkeypatch.setenv("YZT_REAL_TASK_LEASE_SECONDS", "5")
        self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "in_progress", "whitelist_ok": True,
             "started_ts": time.time() - 10},
        ])
        assert RealTaskQueue.reclaim_stale_in_progress() == ["X"]

    def test_write_failure_reports_no_reclaim(self, tmp_path, monkeypatch):
        """写盘失败不得谎报回收成功。"""
        from auto_evolve.engine import real_task_queue as mod
        from auto_evolve.engine.real_task_queue import RealTaskQueue

        self._queue(tmp_path, monkeypatch, [
            {"task_id": "X", "status": "in_progress", "whitelist_ok": True,
             "started_ts": time.time() - 7200},
        ])
        monkeypatch.setattr(mod, "_write_rows", lambda *a, **k: False)
        assert RealTaskQueue.reclaim_stale_in_progress(3600) == []
