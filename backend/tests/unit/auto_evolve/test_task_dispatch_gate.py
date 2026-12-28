# -*- coding: utf-8 -*-
"""任务派单/验收门禁单测（移植自 AgenticCompany2 的 dispatch/accept 语义）。"""
from __future__ import annotations

import pytest

from auto_evolve.engine import task_dispatch_gate as gate


def _row(task_id: str, targets: list[str], status: str = "pending") -> dict:
    return {
        "task_id": task_id,
        "target_files": targets,
        "status": status,
        "whitelist_ok": True,
    }


class TestPureHelpers:
    def test_normalize_path_rejects_absolute_and_traversal(self):
        assert gate.normalize_path("backend/auto_evolve/engine/store.py") == "backend/auto_evolve/engine/store.py"
        assert gate.normalize_path(".\\auto_evolve\\engine\\store.py") == "auto_evolve/engine/store.py"
        assert gate.normalize_path("./a.py") == "a.py"
        assert gate.normalize_path("/etc/passwd") is None
        assert gate.normalize_path("auto_evolve/../secret.py") is None
        assert gate.normalize_path(None) is None

    def test_source_targets_excludes_test_assets(self):
        row = _row("t1", [
            "auto_evolve/engine/store.py",
            "auto_evolve/engine/test_store.py",
            "tests/unit/auto_evolve/test_x.py",
            "auto_evolve/engine/store.py",
        ])
        assert gate.source_targets(row) == ["auto_evolve/engine/store.py"]

    def test_check_overlaps_active_only(self):
        rows = [
            _row("t1", ["auto_evolve/engine/store.py", "auto_evolve/engine/archive.py"]),
            _row("t2", ["auto_evolve/engine/archive.py"], status="in_progress"),
            _row("t3", ["auto_evolve/engine/store.py"], status="resolved"),
        ]
        active = gate.check_overlaps(rows, "t1", active_only=True)
        assert len(active) == 1 and "t2" in active[0] and "archive.py" in active[0]
        all_rows = gate.check_overlaps(rows, "t1", active_only=False)
        assert len(all_rows) == 2
        assert gate.check_overlaps(rows, "missing") == ["找不到任务 missing"]

    def test_porcelain_keeps_leading_status_space(self):
        output = " M backend/auto_evolve/engine/store.py\n?? backend/new_file.py\n"
        assert gate.changed_files_from_porcelain(output) == [
            "backend/auto_evolve/engine/store.py",
            "backend/new_file.py",
        ]

    def test_porcelain_nul_handles_rename_new_path_only(self):
        output = "R  backend/auto_evolve/engine/new.py\0backend/auto_evolve/engine/old.py\0"
        assert gate.changed_files_from_porcelain(output, nul_separated=True) == [
            "backend/auto_evolve/engine/new.py",
        ]

    def test_porcelain_line_rename_takes_new_path(self):
        output = 'R  "backend/old name.py" -> "backend/new name.py"\n'
        assert gate.changed_files_from_porcelain(output) == ["backend/new name.py"]

    def test_check_scope_normalizes_backend_prefix(self):
        allowed = ["auto_evolve/engine/store.py"]
        changed = [
            "backend/auto_evolve/engine/store.py",
            "backend/tests/unit/auto_evolve/test_store.py",
        ]
        assert gate.check_scope(changed, allowed) == []
        outside = gate.check_scope(changed + ["backend/auto_evolve/engine/archive.py"], allowed)
        assert outside == ["auto_evolve/engine/archive.py"]


class TestDispatchAndAcceptGate:
    def test_dispatch_passes_when_in_whitelist_no_overlap_in_scope(self):
        rows = [_row("t1", ["auto_evolve/engine/store.py"])]
        result = gate.dispatch_gate(
            "t1", rows=rows, changed_files=["backend/auto_evolve/engine/store.py"],
        )
        assert result["ok"] is True
        assert result["errors"] == []
        assert result["whitelist_ok"] is True

    def test_dispatch_rejects_overlap_and_outside_changes(self):
        rows = [
            _row("t1", ["auto_evolve/engine/store.py"]),
            _row("t2", ["auto_evolve/engine/store.py"], status="in_progress"),
        ]
        result = gate.dispatch_gate(
            "t1", rows=rows, changed_files=["backend/auto_evolve/engine/archive.py"],
        )
        assert result["ok"] is False
        assert result["overlaps"] and result["outside"]
        assert len(result["errors"]) >= 2

    def test_dispatch_rejects_non_whitelisted_target(self):
        rows = [_row("t1", ["auto_evolve/engine/not_a_real_module.py"])]
        result = gate.dispatch_gate("t1", rows=rows, check_worktree=False)
        assert result["ok"] is False
        assert result["whitelist_ok"] is False

    def test_dispatch_rejects_resolved_task(self):
        rows = [_row("t1", ["auto_evolve/engine/store.py"], status="resolved")]
        result = gate.dispatch_gate("t1", rows=rows, check_worktree=False)
        assert result["ok"] is False
        assert any("状态" in e for e in result["errors"])

    def test_accept_gate_allows_in_scope_and_rejects_outside(self):
        rows = [_row("t1", ["auto_evolve/engine/store.py"])]
        ok = gate.accept_gate(
            "t1", rows=rows, changed_files=["backend/auto_evolve/engine/store.py"],
        )
        assert ok["ok"] is True and ok["outside"] == []
        bad = gate.accept_gate(
            "t1", rows=rows,
            changed_files=["backend/auto_evolve/engine/store.py", "backend/other.py"],
        )
        assert bad["ok"] is False and bad["outside"] == ["other.py"]

    def test_load_rows_and_gate_read_jsonl(self, tmp_path):
        q = tmp_path / "queue.jsonl"
        q.write_text(
            "\n".join([
                "{broken json",
                __import__("json").dumps(_row("t1", ["auto_evolve/engine/store.py"])),
            ]) + "\n",
            encoding="utf-8",
        )
        rows = gate.load_rows(q)
        assert len(rows) == 1
        result = gate.dispatch_gate("t1", queue_path=q, check_worktree=False)
        assert result["ok"] is True


class TestDualChannelFallbackAndBaseline:
    def test_dispatch_channel_distinguishes_wiring_from_llm(self):
        assert gate.dispatch_channel(_row("t1", [])) == "llm"
        assert gate.dispatch_channel({
            "task_id": "w1", "kind": "wiring", "status": "pending",
        }) == "external_wiring"
        assert gate.dispatch_channel({
            "task_id": "w2", "awaiting_external_executor": True, "status": "pending",
        }) == "external_wiring"
        assert gate.dispatch_channel({
            "task_id": "w3", "consumer": "wiring_worker", "status": "pending",
        }) == "external_wiring"

    def test_check_overlaps_exempts_marked_fallback_targets(self):
        rows = [
            {**_row("w1", [gate.FALLBACK_WIRING_TARGET]), "kind": "wiring",
             "target_fallback": True},
            {**_row("w2", [gate.FALLBACK_WIRING_TARGET]), "kind": "wiring",
             "target_fallback": True},
        ]
        assert gate.check_overlaps(rows, "w1") == []
        assert len(gate.check_overlaps(rows, "w1", ignore_fallback=False)) == 1

    def test_check_overlaps_does_not_persist_unmarked_fallback(self):
        rows = [
            {**_row("w1", [gate.FALLBACK_WIRING_TARGET]), "kind": "wiring"},
            {**_row("w2", [gate.FALLBACK_WIRING_TARGET]), "kind": "wiring"},
        ]
        assert len(gate.check_overlaps(rows, "w1")) == 1

    def test_check_overlaps_same_channel_only(self):
        rows = [
            _row("t1", ["auto_evolve/engine/store.py"]),
            {**_row("w1", ["auto_evolve/engine/store.py"]), "kind": "wiring"},
        ]
        assert gate.check_overlaps(rows, "t1", same_channel_only=True) == []
        assert len(gate.check_overlaps(rows, "t1", same_channel_only=False)) == 1

    def test_check_scope_ignores_baseline_changes(self):
        allowed = ["auto_evolve/engine/store.py"]
        baseline = ["backend/auto_evolve/engine/archive.py", "backend/unrelated.py"]
        changed = baseline + [
            "backend/auto_evolve/engine/store.py",
            "backend/auto_evolve/engine/new_violation.py",
        ]
        assert gate.check_scope(changed, allowed, baseline_files=baseline) == [
            "auto_evolve/engine/new_violation.py",
        ]

    def test_dispatch_gate_external_wiring_defers_llm_whitelist(self):
        rows = [{
            **_row("w1", ["core/processor.py"]),
            "kind": "wiring", "awaiting_external_executor": True,
        }]
        result = gate.dispatch_gate(
            "w1", rows=rows,
            changed_files=["backend/core/processor.py"],
        )
        assert result["ok"] is True
        assert result["dispatch_channel"] == "external_wiring"
        assert result["whitelist_ok"] is None and result["whitelist_deferred"] is True

    def test_dispatch_gate_with_baseline_passes_on_dirty_worktree(self):
        rows = [_row("t1", ["auto_evolve/engine/store.py"])]
        baseline = ["backend/auto_evolve/engine/archive.py", "backend/BACKLOG.md"]
        result = gate.dispatch_gate(
            "t1", rows=rows,
            changed_files=baseline + ["backend/auto_evolve/engine/store.py"],
            baseline_files=baseline,
        )
        assert result["ok"] is True
        assert result["baseline_skipped"] == 2 and result["outside"] == []

    def test_accept_gate_with_baseline_passes_on_dirty_worktree(self):
        rows = [_row("t1", ["auto_evolve/engine/store.py"])]
        baseline = ["backend/auto_evolve/engine/archive.py"]
        result = gate.accept_gate(
            "t1", rows=rows,
            changed_files=baseline + ["backend/auto_evolve/engine/store.py"],
            baseline_files=baseline,
        )
        assert result["ok"] is True and result["baseline_skipped"] == 1

    def test_enqueue_wiring_marks_fallback_and_real_target_correctly(self, tmp_path, monkeypatch):
        import json
        from auto_evolve.engine import feature_foundry as ff

        queue = tmp_path / "queue.jsonl"
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
        spec_real = {
            "name": "cap_gate_real", "capability": "demo",
            "consumer": "dual_model_gateway/experience_router.py 的路由函数",
            "target_module": "dual_model_gateway/experience_router.py", "rationale": "",
        }
        spec_default = {
            "name": "cap_gate_default", "capability": "demo",
            "consumer": "nowhere", "target_module": "", "rationale": "",
        }
        ff._enqueue_wiring_task("cap_gate_real", spec_real)
        ff._enqueue_wiring_task("cap_gate_default", spec_default)
        rows = [json.loads(l) for l in queue.read_text(encoding="utf-8").splitlines() if l.strip()]
        by_id = {r["task_id"]: r for r in rows}
        assert by_id["wiring_cap_gate_real"]["target_fallback"] is False
        assert by_id["wiring_cap_gate_default"]["target_fallback"] is True

    def test_daemon_dispatch_check_advisory_vs_enforce(self, tmp_path, monkeypatch):
        import json
        from auto_evolve.engine import real_task_queue as rtq

        q = tmp_path / "queue.jsonl"
        monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(q))
        rows = [
            _row("t1", ["auto_evolve/engine/store.py"]),
            _row("t2", ["auto_evolve/engine/store.py"], status="in_progress"),
        ]
        q.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
        )
        assert rtq.RealTaskQueue.load_all()[0]["task_id"] == "t1"

        advisory = gate.daemon_dispatch_check(rows[0], mode="advisory")
        assert advisory["enabled"] is True and advisory["ok"] is False
        assert advisory["blocked"] is False and advisory["overlaps"]

        enforce = gate.daemon_dispatch_check(rows[0], mode="enforce")
        assert enforce["blocked"] is True and enforce["overlaps"]

        off = gate.daemon_dispatch_check(rows[0], mode="off")
        assert off["enabled"] is False and off["blocked"] is False
