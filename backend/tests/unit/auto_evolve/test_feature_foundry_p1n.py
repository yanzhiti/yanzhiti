# -*- coding: utf-8 -*-
"""P1-N: wiring target derivation, no round=0 ledger rows, fake-terminal requeue."""

import json

from auto_evolve.engine import feature_foundry as ff


def _write_ledger(path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _read_rows(path):
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_enqueue_wiring_uses_spec_target_module(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    spec = {
        "name": "cap_p1n_target",
        "capability": "demo",
        "consumer": "dual_model_gateway/experience_router.py 的候选通道路由排序函数",
        "target_module": "dual_model_gateway/experience_router.py",
        "rationale": "接入真实候选通道路由排序",
    }
    task_id = ff._enqueue_wiring_task("cap_p1n_target", spec)
    assert task_id == "wiring_cap_p1n_target"
    rows = _read_rows(queue)
    task = [r for r in rows if r.get("task_id") == task_id][0]
    assert task["target_files"] == ["dual_model_gateway/experience_router.py"]
    assert "auto_evolve/engine/__init__.py" not in task["target_files"]


def test_enqueue_wiring_default_is_not_misleading_init(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    spec = {"name": "cap_p1n_default", "capability": "demo",
            "consumer": "nowhere", "rationale": "", "target_module": ""}
    task_id = ff._enqueue_wiring_task("cap_p1n_default", spec)
    rows = _read_rows(queue)
    task = [r for r in rows if r.get("task_id") == task_id][0]
    assert task["target_files"] == ["auto_evolve/engine/feature_registry.py"]
    assert "auto_evolve/engine/__init__.py" not in task["target_files"]


def test_check_wiring_without_round_writes_no_round_zero_row(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [
        {"name": "cap_p1n_noround", "status": "adopted", "wired": False,
         "round": 100, "consumer": "nowhere"},
    ])
    before = ledger.read_text(encoding="utf-8")
    res = ff.check_wiring("cap_p1n_noround", ledger_path=ledger, current_round=0)
    assert res["cap_p1n_noround"]["wired"] is False
    assert ledger.read_text(encoding="utf-8") == before
    rows = _read_rows(ledger)
    assert not [r for r in rows
                if r.get("status") == "wiring" and r.get("round") == 0]


def test_recheck_wiring_task_passes_current_round(tmp_path, monkeypatch):
    captured = {}

    def _fake_check_wiring(name=None, round_since=None, ledger_path=None,
                           current_round=0, **kwargs):
        captured["current_round"] = current_round
        return {name: {"wired": False}}

    monkeypatch.setattr(ff, "check_wiring", _fake_check_wiring)
    ledger = tmp_path / "ledger.jsonl"
    task = {"task_id": "wiring_cap_p1n_round",
            "evidence": {"name": "cap_p1n_round"}, "wiring_attempts": 0}
    info = ff.recheck_wiring_task(task, ledger_path=ledger, current_round=7355)
    assert info["outcome"] == "pending"
    assert captured["current_round"] == 7355


def test_failed_wiring_pending_is_not_terminal(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [
        {"name": "cap_p1n_pending", "status": "adopted", "wired": False,
         "round": 100, "consumer": "nowhere"},
    ])
    queue.write_text(json.dumps({
        "task_id": "wiring_cap_p1n_pending", "kind": "wiring", "status": "failed",
        "resolution": "wiring_pending: 未接线，保留待办等待复检",
        "failure_reason": "acceptance_not_resolved:trivial_or_no_net_code_diff",
        "evidence": {"name": "cap_p1n_pending"},
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    res = ff.check_wiring("cap_p1n_pending", ledger_path=ledger, current_round=999)
    assert res["cap_p1n_pending"]["wired"] is False
    assert res["cap_p1n_pending"]["reason"] != "unwired_expired"
    assert res["cap_p1n_pending"]["reason"] == "no_production_reference"


def test_failed_unwired_expired_stays_terminal(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [
        {"name": "cap_p1n_expired", "status": "adopted", "wired": False,
         "round": 100, "consumer": "nowhere"},
    ])
    queue.write_text(json.dumps({
        "task_id": "wiring_cap_p1n_expired", "kind": "wiring", "status": "failed",
        "resolution": "unwired_expired: 复检达上限仍未接线（终态）",
        "failure_reason": "unwired_expired: 复检达上限仍未接线",
        "evidence": {"name": "cap_p1n_expired"},
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    before = ledger.read_text(encoding="utf-8")
    res = ff.check_wiring("cap_p1n_expired", ledger_path=ledger, current_round=999)
    assert res["cap_p1n_expired"]["wired"] is False
    assert res["cap_p1n_expired"]["reason"] == "unwired_expired"
    assert ledger.read_text(encoding="utf-8") == before
