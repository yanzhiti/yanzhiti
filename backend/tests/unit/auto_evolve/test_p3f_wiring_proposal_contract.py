# -*- coding: utf-8 -*-
"""P3-F: wiring proposal 契约 / 队列解耦 / 看板待执行统计。"""

import importlib.util
import json
import uuid
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import real_task_queue as rtq
from auto_evolve.engine.real_task_queue import RealTaskQueue
from auto_evolve.engine.rsi_loop import _is_wiring_real_task

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health_p3f", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)


def _read_rows(path: Path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def _write_rows(path: Path, rows):
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def _adopted_spec(name: str):
    return {
        "name": name,
        "capability": "demo wiring capability",
        "consumer": "core/processor.py 的处理器入口调用",
        "target_module": "core/processor.py",
        "rationale": "core/processor.py 消费",
    }


def test_enqueue_wiring_task_includes_complete_proposal(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    name = "cap_p3f_prop_" + uuid.uuid4().hex[:6]
    task_id = ff._enqueue_wiring_task(name, _adopted_spec(name))
    assert task_id == f"wiring_{name}"
    rows = _read_rows(queue)
    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "wiring"
    assert row["consumer"] == "wiring_worker"
    assert row["awaiting_external_executor"] is True
    assert row["whitelist_ok"] is False
    assert row["evidence"]["bad_targets"] == ["core/processor.py"]
    proposal = row["wiring_proposal"]
    assert proposal["name"] == name
    assert proposal["consumer"] == "core/processor.py 的处理器入口调用"
    assert proposal["target_files"] == ["core/processor.py"]
    assert proposal["suggested_call"] == f'feature_registry.call("{name}", ...)'
    assert proposal["acceptance_grep"] == f'feature_registry.call("{name}"'
    assert proposal["suggested_test"] == f"tests/unit/evolved_features/test_feat_{name}.py"
    assert proposal["whitelist_ok"] is False
    assert proposal["bad_targets"] == ["core/processor.py"]
    assert proposal["awaiting_external_executor"] is True


def test_check_wiring_queued_ledger_has_proposal_and_awaiting_flag(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    name = "cap_p3f_ledger_" + uuid.uuid4().hex[:6]
    ledger = tmp_path / "ledger.jsonl"
    _write_rows(ledger, [{
        "name": name, "status": "adopted", "wired": False, "round": 100,
        "consumer": "core/processor.py 入口",
        "spec": _adopted_spec(name),
    }])
    # age=6 > WIRING_ROUNDS_THRESHOLD(5)：到期紧接下一轮入队
    res = ff.check_wiring(name, ledger_path=ledger, current_round=106)
    assert res[name]["wired"] is False
    lrows = _read_rows(ledger)
    queued = [r for r in lrows if r.get("status") == "wiring_task_queued"]
    assert len(queued) == 1
    qrow = queued[0]
    assert qrow["awaiting_external_executor"] is True
    assert qrow["bad_targets"] == ["core/processor.py"]
    assert qrow["wiring_proposal"]["name"] == name
    assert qrow["wiring_proposal"]["suggested_call"] == f'feature_registry.call("{name}", ...)'
    assert qrow["wiring_proposal"]["acceptance_grep"] == f'feature_registry.call("{name}"'
    assert qrow["wiring_proposal"]["suggested_test"] == (
        f"tests/unit/evolved_features/test_feat_{name}.py"
    )


def test_generic_executor_never_picks_wiring_tasks(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    wiring_wl_true = {
        "task_id": "wiring_cap_wl_true", "kind": "wiring", "consumer": "wiring_worker",
        "status": "pending", "priority": 1, "whitelist_ok": True,
        "created_at": "2026-12-26T00:00:00Z", "wiring_proposal": {"name": "cap_wl_true"},
    }
    wiring_wl_false = {
        "task_id": "wiring_cap_wl_false", "kind": "wiring", "consumer": "wiring_worker",
        "status": "pending", "priority": 2, "whitelist_ok": False,
        "created_at": "2026-12-26T00:00:01Z", "wiring_proposal": {"name": "cap_wl_false"},
    }
    normal = {
        "task_id": "RT-P3F-001", "title": "普通真实任务", "status": "pending",
        "priority": 5, "whitelist_ok": True, "created_at": "2026-12-26T00:00:02Z",
        "target_files": ["src/yanzhiti/local_models/p0_target_mod.py"],
        "acceptance_test": ["tests/test_x.py::test_x"],
    }
    _write_rows(queue, [wiring_wl_true, wiring_wl_false, normal])
    eligible = RealTaskQueue.eligible_pending()
    assert [r["task_id"] for r in eligible] == ["RT-P3F-001"]
    assert RealTaskQueue.next_pending()["task_id"] == "RT-P3F-001"
    pending_wiring = RealTaskQueue.pending_wiring_tasks()
    assert [r["task_id"] for r in pending_wiring] == ["wiring_cap_wl_true", "wiring_cap_wl_false"]
    assert _is_wiring_real_task(wiring_wl_true) is True
    assert _is_wiring_real_task(wiring_wl_false) is True
    assert _is_wiring_real_task(normal) is False
    # 只读判定不触碰队列行（不 mark_in_progress / 不增 attempts）
    rows = _read_rows(queue)
    assert all(r["status"] == "pending" for r in rows)
    assert all("wiring_attempts" not in r for r in rows)


def test_whitelist_false_not_spun_and_external_wiring_completes_next_round(tmp_path, monkeypatch):
    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    name = "cap_p3f_ext_" + uuid.uuid4().hex[:6]
    task_id = "wiring_" + name
    _write_rows(ledger, [{
        "name": name, "status": "adopted", "wired": False, "round": 100,
        "consumer": "core/processor.py 入口", "spec": _adopted_spec(name),
    }])
    ff.check_wiring(name, ledger_path=ledger, current_round=106)
    rows = _read_rows(queue)
    assert rows[0]["task_id"] == task_id and rows[0]["whitelist_ok"] is False
    assert rows[0]["awaiting_external_executor"] is True
    # daemon 通用执行器不会取，也不会空转 attempts
    assert RealTaskQueue.next_pending() is None
    assert RealTaskQueue.eligible_pending() == []
    assert "wiring_attempts" not in _read_rows(queue)[0]

    # 外部 worker 接线后，下一轮复检/解决应正常写 wiring_task_completed + resolved
    monkeypatch.setattr(ff, "_is_production_referenced",
                        lambda nm, root=ff.ROOT: nm == name)
    ok = RealTaskQueue.mark_resolved(task_id)
    assert ok is True
    qrow = _read_rows(queue)[0]
    assert qrow["status"] == "resolved"
    assert qrow["wired"] is True
    assert qrow["wiring_attempts"] == 1
    assert qrow["awaiting_external_executor"] is False
    assert qrow["resolution"].startswith("wiring_verified")
    completed = [r for r in _read_rows(ledger)
                 if r.get("status") == "wiring_task_completed" and r.get("wired")]
    assert completed and completed[0]["name"] == name
    assert completed[0]["awaiting_external_executor"] is False

    # 下一轮 check_wiring 看到 wired 后不再重新入队
    res2 = ff.check_wiring(name, ledger_path=ledger, current_round=107)
    assert res2[name]["wired"] is True
    assert len([r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_queued"]) == 1


def test_dashboard_wiring_queue_fields_and_over5_warning():
    rows = [
        {"round": 100, "name": "cap_pending", "status": "adopted", "wired": False},
        {"round": 101, "name": "cap_pending", "status": "wiring_task_queued",
         "wired": False, "task_id": "wiring_cap_pending", "round": 101,
         "awaiting_external_executor": True, "whitelist_ok": False,
         "bad_targets": ["core/processor.py"],
         "wiring_proposal": {"name": "cap_pending"}},
        {"round": 107, "name": "recent_trial", "status": "rejected", "reason": "other"},
    ]
    result = fh.analyze(rows, 20)
    wq = result["wiring_queue"]
    assert wq["pending"] == 1
    assert wq["awaiting_external_executor"] == 1
    assert wq["oldest_age_rounds"] == 6
    assert wq["threshold_rounds"] == 5
    assert wq["over_threshold_count"] == 1
    assert wq["warning"] is True
    item = wq["items"][0]
    assert item["name"] == "cap_pending"
    assert item["task_id"] == "wiring_cap_pending"
    assert item["age_rounds"] == 6
    assert item["over_threshold"] is True
    assert item["awaiting_external_executor"] is True
    assert item["whitelist_ok"] is False
    assert item["bad_targets"] == ["core/processor.py"]
    assert item["has_wiring_proposal"] is True
    wired_item = next(i for i in result["wired"]["items"] if i["name"] == "cap_pending")
    assert wired_item["awaiting_external_executor"] is True

    text = fh.format_text(result)
    assert "接线待执行:" in text
    assert "pending=1" in text
    assert "oldest_age=6" in text
    assert "超5轮告警" in text
    assert "awaiting_external_executor=True" in text


def test_dashboard_pending_clears_after_completion():
    rows = [
        {"round": 100, "name": "cap_done", "status": "adopted", "wired": False},
        {"round": 101, "name": "cap_done", "status": "wiring_task_queued",
         "wired": False, "task_id": "wiring_cap_done", "round": 101,
         "awaiting_external_executor": True, "wiring_proposal": {"name": "cap_done"}},
        {"ts": 200.0, "name": "cap_done", "status": "wiring_task_completed",
         "wired": True, "awaiting_external_executor": False},
        {"round": 110, "name": "trial", "status": "rejected", "reason": "other"},
    ]
    result = fh.analyze(rows, 20)
    assert result["wiring_queue"]["pending"] == 0
    assert result["wiring_queue"]["warning"] is False
    wired_item = result["wired"]["items"][0]
    assert wired_item["wired"] is True
    assert wired_item["awaiting_external_executor"] is False
