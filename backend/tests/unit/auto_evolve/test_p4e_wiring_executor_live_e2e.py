# -*- coding: utf-8 -*-
"""P4-E: wiring_executor live 端到端闭环（真实消费方副本 + 隔离临时树）。

覆盖：
- 复制真实 dual_model_gateway/experience_router.py 到临时树，构造 pending wiring 任务，
  经 run_pending 注入 helper/调用点、生成并跑通单测、回写账本 wired=true、队列 resolved/wired=true；
- 非法目标与测试失败路径：任务保持 pending，目标文件字节不变，账本不出现 wired=true；
- 全程不触碰生产账本与生产队列。
"""

import ast
import hashlib
import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import wiring_executor as we
from auto_evolve.engine.real_task_queue import RealTaskQueue

_REAL_CONSUMER = "dual_model_gateway/experience_router.py"
_REAL_REPO = Path(__file__).resolve().parents[3]
_PROD_LEDGER = _REAL_REPO / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
_PROD_QUEUE = _REAL_REPO / "auto_evolve" / "engine" / "data" / "real_task_queue.jsonl"


def _md5(path: Path) -> str:
    if not path.exists():
        return "<missing>"
    return hashlib.md5(path.read_bytes()).hexdigest()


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


def _setup_live(tmp_path: Path, monkeypatch, name: str,
                broken_consumer: bool = False):
    root = tmp_path / "repo"
    target = root / _REAL_CONSUMER
    target.parent.mkdir(parents=True, exist_ok=True)
    real_text = (_REAL_REPO / _REAL_CONSUMER).read_text(encoding="utf-8")
    if broken_consumer:
        real_text = real_text.rstrip("\n") + (
            "\n\nraise RuntimeError('p4e intentional import failure')\n")
    target.write_text(real_text, encoding="utf-8")

    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    archive = tmp_path / "archive.json"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(archive))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    real_ref = ff._is_production_referenced
    monkeypatch.setattr(
        ff, "_is_production_referenced",
        lambda nm, root=None: real_ref(nm, root if root is not None else (
            tmp_path / "repo")))

    task_id = f"wiring_{name}"
    wiring_row = {
        "task_id": task_id, "kind": "wiring", "consumer": "wiring_worker",
        "status": "pending", "priority": 1, "whitelist_ok": False,
        "target_files": [_REAL_CONSUMER],
        "evidence": {"name": name, "bad_targets": ["dual_model_gateway/gateway.py"]},
        "wiring_proposal": {
            "name": name,
            "consumer": "dual_model_gateway/experience_router.py 的 ExperienceRouter",
            "target_files": [_REAL_CONSUMER],
            "suggested_call": f'feature_registry.call("{name}", ...)',
            "acceptance_grep": f'feature_registry.call("{name}"',
            "suggested_test": f"tests/unit/evolved_features/test_feat_{name}.py",
            "whitelist_ok": False,
            "bad_targets": ["dual_model_gateway/gateway.py"],
            "awaiting_external_executor": True,
        },
        "created_at": "2026-12-26T00:00:00Z",
    }
    _write_rows(queue, [wiring_row])
    _write_rows(ledger, [{
        "round": 100, "name": name, "status": "adopted", "wired": False,
        "consumer": "dual_model_gateway/experience_router.py 的 ExperienceRouter",
    }])
    return root, queue, ledger, target, task_id


def test_live_pending_wiring_end_to_end_on_real_consumer_copy(tmp_path, monkeypatch):
    prod_ledger_before = _md5(_PROD_LEDGER)
    prod_queue_before = _md5(_PROD_QUEUE)
    root, queue, ledger, target, task_id = _setup_live(
        tmp_path, monkeypatch, "p4e_live_ok")

    res = we.run_pending(max_tasks=1, root=root)
    assert res["count"] == 1, res
    item = res["processed"][0]
    assert item["outcome"] == "wired", item
    assert item["wired"] is True

    text = target.read_text(encoding="utf-8")
    assert f"def _call_evolved_p4e_live_ok(" in text
    assert 'feature_registry.call("p4e_live_ok"' in text
    ast.parse(text)

    test_file = root / "tests" / "unit" / "evolved_features" / "test_feat_p4e_live_ok.py"
    assert test_file.exists()
    test_text = test_file.read_text(encoding="utf-8")
    assert "test_wiring_calls_feature_registry" in test_text
    ok, out = we._run_pytest(test_file)
    assert ok, out

    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "resolved"
    assert qrow["wired"] is True
    assert qrow["awaiting_external_executor"] is False
    assert qrow["resolution"].startswith("wiring_verified")

    lrows = _read_rows(ledger)
    completed = [r for r in lrows
                 if r.get("status") == "wiring_task_completed" and r.get("wired")]
    assert completed, lrows
    assert completed[0]["name"] == "p4e_live_ok"
    assert completed[0]["task_id"] == task_id

    assert _md5(_PROD_LEDGER) == prod_ledger_before
    assert _md5(_PROD_QUEUE) == prod_queue_before


def test_live_bad_target_keeps_pending_and_bytes_unchanged(tmp_path, monkeypatch):
    root, queue, ledger, target, task_id = _setup_live(
        tmp_path, monkeypatch, "p4e_bad_target")
    original = target.read_bytes()
    rows = _read_rows(queue)
    rows[0]["wiring_proposal"]["target_files"] = [
        _REAL_CONSUMER, "tests/unit/auto_evolve/test_existing.py"]
    _write_rows(queue, rows)

    res = we.run_pending(max_tasks=1, root=root)
    item = res["processed"][0]
    assert item["outcome"] == "failed"
    assert item["reason"] == "bad_targets"
    assert target.read_bytes() == original
    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"
    assert "wiring_pending" in str(qrow.get("resolution") or "")
    assert not [r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_completed" and r.get("wired")]


def test_live_test_failure_rolls_back_pending_and_bytes_unchanged(tmp_path, monkeypatch):
    root, queue, ledger, target, task_id = _setup_live(
        tmp_path, monkeypatch, "p4e_test_fail", broken_consumer=True)
    original = target.read_bytes()

    res = we.run_pending(max_tasks=1, root=root)
    item = res["processed"][0]
    assert item["outcome"] == "failed", item
    assert item["reason"] == "staged_test_failed", item
    assert target.read_bytes() == original
    assert "_call_evolved_p4e_test_fail" not in target.read_text(encoding="utf-8")
    test_file = root / "tests" / "unit" / "evolved_features" / "test_feat_p4e_test_fail.py"
    assert not test_file.exists()
    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"
    assert "wiring_pending" in str(qrow.get("resolution") or "")
    assert qrow["wiring_attempts"] == 1
    assert not [r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_completed" and r.get("wired")]
