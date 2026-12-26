# -*- coding: utf-8 -*-
"""P3-A: adopted 能力 5 轮观察窗到期后的紧接下一轮接线提案测试。"""

import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff


def _write_ledger(path: Path, rows):
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )


def _read_rows(path: Path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _adopted_row(name: str, adopt_round: int):
    return {
        "name": name,
        "status": "adopted",
        "wired": False,
        "round": adopt_round,
        "consumer": "core/processor.py 中调用",
        "spec": {
            "name": name,
            "capability": "demo capability",
            "consumer": "core/processor.py 中调用",
            "target_module": "core/processor.py",
        },
    }


def test_unwired_adopted_queues_on_round_right_after_window(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [_adopted_row("cap_p3a_next_round", 100)])

    # 第一轮检查：只记账不提前入队
    r1 = ff.check_wiring("cap_p3a_next_round", ledger_path=ledger, current_round=101)
    assert r1["cap_p3a_next_round"]["wired"] is False
    assert r1["cap_p3a_next_round"]["reason"] == "no_production_reference"
    assert not [r for r in _read_rows(ledger) if r.get("status") == "wiring_task_queued"]
    assert _read_rows(queue) == []

    # 5 轮窗口到期那一轮（age=5）仍不入队
    ff.check_wiring("cap_p3a_next_round", ledger_path=ledger, current_round=105)
    assert not [r for r in _read_rows(ledger) if r.get("status") == "wiring_task_queued"]

    # 紧接下一轮（age=6）必须入队并记账
    r6 = ff.check_wiring("cap_p3a_next_round", ledger_path=ledger, current_round=106)
    assert r6["cap_p3a_next_round"]["wired"] is False
    queued_rows = [r for r in _read_rows(ledger) if r.get("status") == "wiring_task_queued"]
    assert len(queued_rows) == 1
    assert queued_rows[0]["round"] == 106
    assert queued_rows[0]["task_id"] == "wiring_cap_p3a_next_round"
    tasks = _read_rows(queue)
    assert len([t for t in tasks if t.get("task_id") == "wiring_cap_p3a_next_round"]) == 1
    assert tasks[0]["status"] == "pending"

    # 幂等：后续轮次不重复入队、不重复写 wiring_task_queued 行
    ff.check_wiring("cap_p3a_next_round", ledger_path=ledger, current_round=111)
    ff.check_wiring("cap_p3a_next_round", ledger_path=ledger, current_round=116)
    assert len([t for t in _read_rows(queue)
                if t.get("task_id") == "wiring_cap_p3a_next_round"]) == 1
    assert len([r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_queued"]) == 1


def test_delayed_first_check_still_queues_next_round(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [_adopted_row("cap_p3a_delayed", 100)])

    # 首次检查已到窗口到期轮（age=5），不入队
    ff.check_wiring("cap_p3a_delayed", ledger_path=ledger, current_round=105)
    assert not [r for r in _read_rows(ledger) if r.get("status") == "wiring_task_queued"]

    # 下一轮（age=6）即使距上次检查仅 1 轮，也必须绕过节流立即复检并入队
    res = ff.check_wiring("cap_p3a_delayed", ledger_path=ledger, current_round=106)
    assert res["cap_p3a_delayed"]["wired"] is False
    assert len([r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_queued" and r.get("round") == 106]) == 1
    assert len([t for t in _read_rows(queue)
                if t.get("task_id") == "wiring_cap_p3a_delayed"]) == 1


def test_wired_capability_never_queues(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    ledger = tmp_path / "ledger.jsonl"
    _write_ledger(ledger, [_adopted_row("cap_p3a_wired", 100)])
    monkeypatch.setattr(ff, "_is_production_referenced", lambda name, root=ff.ROOT: True)

    res = ff.check_wiring("cap_p3a_wired", ledger_path=ledger, current_round=101)
    assert res["cap_p3a_wired"]["wired"] is True

    for rnd in (106, 111, 120):
        res = ff.check_wiring("cap_p3a_wired", ledger_path=ledger, current_round=rnd)
        assert res["cap_p3a_wired"]["wired"] is True
    assert not [r for r in _read_rows(ledger) if r.get("status") == "wiring_task_queued"]
    assert _read_rows(queue) == []
