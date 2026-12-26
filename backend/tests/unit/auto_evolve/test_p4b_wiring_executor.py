# -*- coding: utf-8 -*-
"""P4-B: 自动 wiring 执行器（成功接线落账 / 失败回滚 pending / 不碰通用执行器 / 幂等）。"""

import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import wiring_executor as we
from auto_evolve.engine.real_task_queue import RealTaskQueue


def _write_rows(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8")


def _read_rows(path: Path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def _setup(tmp_root: Path, tmp_path: Path, monkeypatch, name: str,
           with_adopted: bool = True):
    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    archive = tmp_path / "archive.json"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(archive))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    real_ref = ff._is_production_referenced
    monkeypatch.setattr(
        ff, "_is_production_referenced",
        lambda nm, root=None: real_ref(nm, tmp_root))
    target = tmp_root / "core" / "consumer.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "# -*- coding: utf-8 -*-\n"
        "def consume(x):\n"
        "    return {'ok': True, 'x': x}\n",
        encoding="utf-8")
    task_id = f"wiring_{name}"
    wiring_row = {
        "task_id": task_id, "kind": "wiring", "consumer": "wiring_worker",
        "status": "pending", "priority": 1, "whitelist_ok": False,
        "target_files": ["core/consumer.py"],
        "evidence": {"name": name, "bad_targets": ["core/consumer.py"]},
        "wiring_proposal": {
            "name": name,
            "consumer": "core/consumer.py 的消费入口",
            "target_files": ["core/consumer.py"],
            "suggested_call": f'feature_registry.call("{name}", ...)',
            "acceptance_grep": f'feature_registry.call("{name}"',
            "suggested_test": f"tests/unit/evolved_features/test_feat_{name}.py",
            "whitelist_ok": False,
            "bad_targets": ["core/consumer.py"],
            "awaiting_external_executor": True,
        },
        "created_at": "2026-12-26T00:00:00Z",
    }
    generic_row = {
        "task_id": "RT-P4B-GENERIC", "title": "普通真实任务", "status": "pending",
        "priority": 5, "whitelist_ok": True,
        "target_files": ["core/consumer.py"],
        "created_at": "2026-12-26T00:00:01Z",
    }
    _write_rows(queue, [wiring_row, generic_row])
    ledger_rows = []
    if with_adopted:
        ledger_rows.append({
            "round": 100, "name": name, "status": "adopted", "wired": False,
            "consumer": "core/consumer.py 的消费入口",
        })
    _write_rows(ledger, ledger_rows)
    return queue, ledger, target, task_id


def _make_root(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "core").mkdir(parents=True, exist_ok=True)
    return root


def test_run_pending_wires_consumer_resolves_queue_and_ledger(tmp_path, monkeypatch):
    root = _make_root(tmp_path)
    name = "p4b_cap_ok"
    queue, ledger, target, task_id = _setup(root, tmp_path, monkeypatch, name)

    res = we.run_pending(max_tasks=1, root=root)
    assert res["count"] == 1
    item = res["processed"][0]
    assert item["outcome"] == "wired", item
    assert item["wired"] is True

    text = target.read_text(encoding="utf-8")
    assert f'feature_registry.call("{name}"' in text
    assert f"def _call_evolved_{name}(" in text
    test_file = root / "tests" / "unit" / "evolved_features" / f"test_feat_{name}.py"
    assert test_file.exists()
    assert "test_wiring_calls_feature_registry" in test_file.read_text(encoding="utf-8")

    qrows = {r["task_id"]: r for r in _read_rows(queue)}
    assert qrows[task_id]["status"] == "resolved"
    assert qrows[task_id]["wired"] is True
    assert qrows[task_id]["awaiting_external_executor"] is False
    # 通用任务不被触碰
    assert qrows["RT-P4B-GENERIC"]["status"] == "pending"
    assert "wiring_attempts" not in qrows["RT-P4B-GENERIC"]

    lrows = _read_rows(ledger)
    completed = [r for r in lrows
                 if r.get("status") == "wiring_task_completed" and r.get("wired")]
    assert completed and completed[0]["name"] == name
    assert completed[0]["task_id"] == task_id


def test_repeated_run_is_idempotent(tmp_path, monkeypatch):
    root = _make_root(tmp_path)
    name = "p4b_cap_idem"
    queue, ledger, target, task_id = _setup(root, tmp_path, monkeypatch, name)
    first = we.run_pending(max_tasks=1, root=root)
    assert first["processed"][0]["outcome"] == "wired"
    before_text = target.read_text(encoding="utf-8")
    before_queue = _read_rows(queue)
    before_ledger = _read_rows(ledger)
    assert before_text.count(f"def _call_evolved_{name}(") == 1

    second = we.run_pending(max_tasks=1, root=root)
    assert second["count"] == 0
    assert target.read_text(encoding="utf-8") == before_text
    assert target.read_text(encoding="utf-8").count(
        f"def _call_evolved_{name}(") == 1
    assert _read_rows(queue) == before_queue
    assert _read_rows(ledger) == before_ledger


def test_failure_rolls_back_consumer_and_keeps_wiring_pending(tmp_path, monkeypatch):
    root = _make_root(tmp_path)
    name = "p4b_cap_fail"
    # 无 adopted 账本行 → 真实落盘后 mark_resolved/recheck 不会判 wired → 触发回滚
    queue, ledger, target, task_id = _setup(
        root, tmp_path, monkeypatch, name, with_adopted=False)
    original = target.read_text(encoding="utf-8")

    res = we.run_pending(max_tasks=1, root=root)
    assert res["count"] == 1
    item = res["processed"][0]
    assert item["outcome"] == "failed", item
    assert "mark_resolved_not_wired" in item["reason"]
    assert target.read_text(encoding="utf-8") == original
    assert f"_call_evolved_{name}" not in target.read_text(encoding="utf-8")
    test_file = root / "tests" / "unit" / "evolved_features" / f"test_feat_{name}.py"
    assert not test_file.exists()
    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"
    assert "wiring_pending" in str(qrow.get("resolution") or "")
    assert qrow["wiring_attempts"] == 1
    assert qrow["awaiting_external_executor"] is True


def test_bad_or_test_targets_are_rejected_without_modification(tmp_path, monkeypatch):
    root = _make_root(tmp_path)
    name = "p4b_cap_bad"
    queue, ledger, target, task_id = _setup(root, tmp_path, monkeypatch, name)
    test_target = root / "tests" / "unit" / "auto_evolve" / "test_existing.py"
    test_target.parent.mkdir(parents=True, exist_ok=True)
    test_target.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    rows = _read_rows(queue)
    rows[0]["wiring_proposal"]["target_files"] = ["tests/unit/auto_evolve/test_existing.py"]
    _write_rows(queue, rows)
    original_test = test_target.read_text(encoding="utf-8")

    res = we.run_pending(max_tasks=1, root=root)
    item = res["processed"][0]
    assert item["outcome"] == "failed"
    assert item["reason"] == "bad_targets"
    assert test_target.read_text(encoding="utf-8") == original_test
    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"


def test_generic_executor_never_consumes_wiring(tmp_path, monkeypatch):
    root = _make_root(tmp_path)
    name = "p4b_cap_generic"
    queue, ledger, target, task_id = _setup(root, tmp_path, monkeypatch, name)
    eligible = RealTaskQueue.eligible_pending()
    assert [r["task_id"] for r in eligible] == ["RT-P4B-GENERIC"]
    assert RealTaskQueue.next_pending()["task_id"] == "RT-P4B-GENERIC"
    pending_wiring = RealTaskQueue.pending_wiring_tasks()
    assert [r["task_id"] for r in pending_wiring] == [task_id]
    # 执行器只处理 wiring 行，通用行保持 pending
    we.run_pending(max_tasks=1, root=root)
    qrows = {r["task_id"]: r for r in _read_rows(queue)}
    assert qrows["RT-P4B-GENERIC"]["status"] == "pending"
