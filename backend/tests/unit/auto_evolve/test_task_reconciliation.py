# -*- coding: utf-8 -*-
"""任务对账、预算预占与执行隔离单测（Paperclip + Orca 架构移植）。"""
from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest

from auto_evolve.engine import task_reconciliation as rec


def _row(task_id: str, **kw) -> dict:
    row = {"task_id": task_id, "status": "pending", "target_files": []}
    row.update(kw)
    return row


def _write_queue(path, rows):
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _read_queue(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


class TestStrandedReconciliation:
    def test_classify_task_four_states(self):
        now = 1000.0
        assert rec.classify_task(_row("t", status="resolved"), now)["state"] == "terminal"
        assert rec.classify_task(_row("t", status="failed"), now)["state"] == "terminal"
        assert rec.classify_task(
            _row("t", status="in_progress", awaiting_external_executor=True), now,
        )["state"] == "waiting"
        assert rec.classify_task(
            _row("t", status="in_progress", started_ts=990.0), now, lease_seconds=60,
        )["state"] == "active"
        assert rec.classify_task(
            _row("t", status="in_progress", started_ts=900.0), now, lease_seconds=60,
        ) == {"state": "stranded", "reason": "lease_expired"}
        assert rec.classify_task(
            _row("t", status="in_progress", started_ts=None), now, lease_seconds=60,
        )["state"] == "stranded"
        assert rec.classify_task(
            _row("t", status="pending", started_ts=950.0), now,
        )["state"] == "stranded"
        assert rec.classify_task(_row("t", status="pending"), now)["state"] == "active"

    def test_wake_is_idempotent_and_consumable(self):
        row = _row("t")
        assert rec.request_wake(row, "reconcile:lease_expired") is True
        token = row["wake_token"]
        assert rec.request_wake(row, "reconcile:lease_expired") is False
        assert row["wake_token"] == token and row["wake_count"] == 1
        assert rec.consume_wake(row) is True
        assert rec.consume_wake(row) is False
        assert "wake_consumed_at" in row

    def test_reconcile_reclaims_expired_and_dispatches_wake(self, tmp_path, monkeypatch):
        q = tmp_path / "queue.jsonl"
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        rows = [
            _row("t1", status="in_progress", started_ts=900.0),
            _row("t2", status="pending", wait_reason="awaiting_external_executor"),
        ]
        _write_queue(q, rows)
        report = rec.reconcile_assigned_tasks(now=1000.0, lease_seconds=60)
        assert report["ok"] is True
        assert report["reclaimed"] == ["t1"]
        assert report["wake_dispatched"] == ["t1"]
        assert report["states"]["waiting"] == 1
        after = {r["task_id"]: r for r in _read_queue(q)}
        assert after["t1"]["status"] == "pending"
        assert after["t1"]["retry_count"] == 1
        assert after["t1"]["wake_token"]
        assert "started_ts" not in after["t1"]
        assert "wake_token" not in after["t2"]

    def test_reconcile_bounded_retry_and_backoff(self):
        rows = [_row("t1", status="in_progress", started_ts=900.0)]
        first = rec.reconcile_assigned_tasks(
            rows=rows, now=1000.0, lease_seconds=60, max_retry=2, backoff_sec=30,
            write_back=False,
        )
        assert first["wake_dispatched"] == ["t1"]
        # 未消费 wake 属于持久等待理由，不重复派发也不算违例
        second = rec.reconcile_assigned_tasks(
            rows=rows, now=1010.0, lease_seconds=60, max_retry=2, backoff_sec=30,
            write_back=False,
        )
        assert second["ok"] is True and second["wake_dispatched"] == []
        assert second["states"]["waiting"] == 1
        assert any(x["task_id"] == "t1" for x in second["awaiting_wake"])

        def _stranded_again():
            rec.consume_wake(rows[0])
            rows[0]["status"] = "in_progress"
            rows[0]["started_ts"] = 900.0
            rows[0]["wait_reason"] = ""

        # wake 消费后立刻又崩：backoff 窗口内进入持久等待理由 retry_backoff
        _stranded_again()
        third = rec.reconcile_assigned_tasks(
            rows=rows, now=1010.0, lease_seconds=60, max_retry=2, backoff_sec=30,
            write_back=False,
        )
        assert third["ok"] is True and rows[0]["wait_reason"] == "retry_backoff"
        # 超过 backoff 后第二次重试
        _stranded_again()
        fourth = rec.reconcile_assigned_tasks(
            rows=rows, now=1050.0, lease_seconds=60, max_retry=2, backoff_sec=30,
            write_back=False,
        )
        assert fourth["wake_dispatched"] == ["t1"]
        # 已达上限：需人工介入
        _stranded_again()
        fifth = rec.reconcile_assigned_tasks(
            rows=rows, now=1100.0, lease_seconds=60, max_retry=2, backoff_sec=30,
            write_back=False,
        )
        assert fifth["ok"] is False
        assert rows[0]["wait_reason"] == "retry_exhausted"
        assert fifth["violations"]


class TestBudgetLedger:
    def test_reserve_idempotent_and_reject_over_budget(self, tmp_path):
        ledger = rec.BudgetLedger(tmp_path / "budget.json", token_limit=100, cost_limit_usd=5.0)
        ok1 = ledger.reserve("t1", 60, 2.0)
        ok2 = ledger.reserve("t1", 60, 2.0)
        assert ok1["ok"] is True and ok2["reason"] == "already_reserved"
        assert ledger.reserve("t2", 50, 0.0)["reason"] == "budget_exceeded"
        assert ledger.reserve("t3", 10, 4.0)["reason"] == "budget_exceeded"
        assert ledger.reserve("t4", 40, 3.0)["ok"] is True
        snap = ledger.snapshot()
        assert snap["reserved_tokens"] == 100
        assert snap["available_tokens"] == 0

    def test_release_and_settle_atomic_with_queue(self, tmp_path, monkeypatch):
        q = tmp_path / "queue.jsonl"
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        ledger = rec.BudgetLedger(tmp_path / "budget.json", token_limit=1000, cost_limit_usd=10.0)
        _write_queue(q, [_row("t1", status="in_progress", started_ts=time.time())])
        assert ledger.reserve("t1", 200, 1.0)["ok"] is True
        assert ledger.release("t1") is True
        assert ledger.snapshot()["reserved_tokens"] == 0

        assert ledger.reserve("t1", 200, 1.0)["ok"] is True
        res = ledger.settle("t1", "resolved", actual_tokens=180, actual_cost_usd=0.9,
                            queue_path=q, extra={"resolution": "verified"})
        assert res["ok"] is True and res["status"] == "resolved"
        snap = ledger.snapshot()
        assert snap["spent_tokens"] == 180 and snap["reservations"] == 0
        assert snap["available_tokens"] == 820
        row = _read_queue(q)[0]
        assert row["status"] == "resolved" and row["tokens_used"] == 180
        assert row["cost_usd"] == 0.9 and row["resolution"] == "verified"
        assert "started_ts" not in row
        assert ledger.settle("t1", "unknown")["ok"] is False

    def test_settle_rejects_bad_status_without_writing(self, tmp_path):
        ledger = rec.BudgetLedger(tmp_path / "budget.json")
        assert ledger.settle("t1", "pending")["ok"] is False
        assert ledger.snapshot()["spent_tokens"] == 0


class TestTaskWorktreeAndSession:
    def test_worktree_name_deterministic_and_no_push_contract(self):
        n1 = rec.task_worktree_name("RT-P3F-001")
        n2 = rec.task_worktree_name("RT-P3F-001")
        assert n1 == n2 and n1.startswith("pc-")
        assert rec.task_worktree_name("other") != n1
        assert rec.assert_no_push(["git", "status"]) is True
        assert rec.assert_no_push(["git", "push", "origin", "main"]) is False
        assert rec.assert_no_push(["git", "-C", "repo", "push"]) is False
        assert rec.assert_no_push(["python", "run.py", "push"]) is True

    def test_ensure_task_worktree_is_idempotent(self, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
        (repo / "a.txt").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=str(repo), check=True)
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=t@local",
             "commit", "-q", "-m", "init"], cwd=str(repo), check=True,
        )
        monkeypatch_env = {"YZT_LINEAGE_WORKTREE_DIR": str(tmp_path / "wts")}
        import os
        old = os.environ.get("YZT_LINEAGE_WORKTREE_DIR")
        os.environ["YZT_LINEAGE_WORKTREE_DIR"] = str(tmp_path / "wts")
        try:
            p1 = rec.ensure_task_worktree(str(repo), "RT-001")
            assert p1 is not None and (p1 / "a.txt").is_file()
            p2 = rec.ensure_task_worktree(str(repo), "RT-001")
            assert p2 == p1
            assert rec.remove_task_worktree(str(repo), "RT-001") is True
            assert not p1.exists()
        finally:
            if old is None:
                os.environ.pop("YZT_LINEAGE_WORKTREE_DIR", None)
            else:
                os.environ["YZT_LINEAGE_WORKTREE_DIR"] = old

    def test_session_store_and_file_polling(self, tmp_path):
        store = rec.SessionFileStore(str(tmp_path), "RT-001")
        assert store.get() is None
        assert store.set("sess-abc") is True
        assert store.get() == "sess-abc"

        code = (
            "import sys, pathlib; "
            "p = pathlib.Path(sys.argv[1]); "
            "p.write_text('ok\\n', encoding='utf-8'); "
            "pathlib.Path(sys.argv[2]).write_text('0', encoding='utf-8')"
        )
        out = tmp_path / "out.log"
        exitf = tmp_path / "exit.code"
        res = rec.run_with_file_polling(
            [sys.executable, "-c", code, str(out), str(exitf)],
            worktree_root=str(tmp_path), task_id="RT-001",
            stdout_file=out, exit_file=exitf, poll_interval=0.05, timeout=10,
        )
        assert res["ok"] is True and res["exit_code"] == 0
        assert exitf.read_text(encoding="utf-8") == "0"
        assert store.get() == "sess-abc"  # 正常执行不清除 session

        stale_code = "print('Error: session not found: sess-abc')"
        res2 = rec.run_with_file_polling(
            [sys.executable, "-c", stale_code],
            worktree_root=str(tmp_path), task_id="RT-001", poll_interval=0.05, timeout=10,
        )
        assert res2["stale_session"] is True
        assert store.get() is None  # stale-session 自愈已清除

        res3 = rec.run_with_file_polling(
            [sys.executable, "-c", "import time; time.sleep(5)"],
            worktree_root=str(tmp_path), task_id="RT-002", poll_interval=0.05, timeout=0.3,
        )
        assert res3["timed_out"] is True
        assert res3["ok"] is False


def test_rsi_status_queue_audit_readonly(tmp_path, monkeypatch):
    """/api/rsi/status 只读透出 daemon 心跳的 queue_audit，脱敏且异常降级空字典。"""
    sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3] / "src"))
    from yanzhiti.app.routers import rsi

    hb = tmp_path / "rsi_heartbeat.json"
    monkeypatch.setattr(rsi, "_DAEMON_HEARTBEAT_PATH", str(hb))
    assert rsi._read_daemon_queue_audit() == {}

    hb.write_text(json.dumps({
        "timestamp": "2026-12-28T10:00:00Z",
        "queue_audit": {
            "reconcile_ok": False,
            "stranded": 2,
            "wake_dispatched": 1,
            "violations": ["stranded C:\\Users\\secret\\x.py"],
            "budget_available_tokens": 12288,
            "budget_reservations": 1,
            "unexpected": "ignored",
        },
    }), encoding="utf-8")
    audit = rsi._read_daemon_queue_audit()
    assert audit["reconcile_ok"] is False
    assert audit["stranded"] == 2
    assert audit["budget_available_tokens"] == 12288
    assert audit["heartbeat_ts"] == "2026-12-28T10:00:00Z"
    assert "unexpected" not in audit
    assert len(audit["violations"]) == 1
    assert "[path]" in audit["violations"][0]
    assert "C:\\Users\\secret" not in audit["violations"][0]

    hb.write_text("{broken", encoding="utf-8")
    assert rsi._read_daemon_queue_audit() == {}
