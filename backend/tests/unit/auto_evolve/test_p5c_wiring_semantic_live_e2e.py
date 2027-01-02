# -*- coding: utf-8 -*-
"""P5-C: semantic wiring injection (in-function call) + live pending e2e.

Uses real consumer copies in an isolated temp tree and isolated queue/ledger;
production queue/ledger are never touched.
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
    return hashlib.md5(path.read_bytes()).hexdigest() if path.exists() else "<missing>"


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


def _setup_live(tmp_path: Path, monkeypatch, name: str):
    root = tmp_path / "repo"
    target = root / _REAL_CONSUMER
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text((_REAL_REPO / _REAL_CONSUMER).read_text(encoding="utf-8"),
                      encoding="utf-8")
    queue = tmp_path / "queue.jsonl"
    ledger = tmp_path / "ledger.jsonl"
    archive = tmp_path / "archive.json"
    monkeypatch.setenv("YZT_REAL_TASK_QUEUE", str(queue))
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(archive))
    monkeypatch.setattr(ff, "LEDGER", ledger)
    real_ref = ff._is_production_referenced
    monkeypatch.setattr(
        ff, "_is_production_referenced",
        lambda nm, root=None: real_ref(nm, root if root is not None else (tmp_path / "repo")))
    task_id = f"wiring_{name}"
    wiring_row = {
        "task_id": task_id, "kind": "wiring", "consumer": "wiring_worker",
        "status": "pending", "priority": 1, "whitelist_ok": False,
        "target_files": [_REAL_CONSUMER],
        "evidence": {"name": name},
        "wiring_proposal": {
            "name": name,
            "consumer": "dual_model_gateway/experience_router.py 的 ExperienceRouter",
            "target_files": [_REAL_CONSUMER],
            "suggested_call": f'feature_registry.call("{name}", ...)',
            "acceptance_grep": f'feature_registry.call("{name}"',
            "suggested_test": f"tests/unit/evolved_features/test_feat_{name}.py",
            "whitelist_ok": False,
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


def _method_has_call(text: str, cls_name: str, method_name: str, cap: str) -> bool:
    tree = ast.parse(text)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls_name:
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == method_name:
                    for sub in ast.walk(item):
                        if (isinstance(sub, ast.Call)
                                and isinstance(sub.func, ast.Attribute)
                                and sub.func.attr == "call"
                                and sub.args
                                and isinstance(sub.args[0], ast.Constant)
                                and sub.args[0].value == cap):
                            return True
    return False


def test_live_pending_semantic_wiring_on_real_consumer_copy(tmp_path, monkeypatch):
    prod_ledger_before = _md5(_PROD_LEDGER)
    prod_queue_before = _md5(_PROD_QUEUE)
    name = "p5c_sem_live"
    root, queue, ledger, target, task_id = _setup_live(tmp_path, monkeypatch, name)

    res = we.run_pending(max_tasks=1, root=root)
    assert res["count"] == 1, res
    item = res["processed"][0]
    assert item["outcome"] == "wired", item
    assert item["wired"] is True
    assert item["injection_mode"] == "semantic", item
    assert item["fallback_reason"] == "", item
    assert "ExperienceRouter.should_upgrade" in item["entries"], item

    text = target.read_text(encoding="utf-8")
    ast.parse(text)
    assert f"# P5C-SEMANTIC-WIRING: {name} in ExperienceRouter.should_upgrade" in text
    assert _method_has_call(text, "ExperienceRouter", "should_upgrade", name)
    assert 'feature_registry.call("' + name + '")' in text
    # semantic block is fail-open (try/except) with a runtime switch
    assert 'YZT_WIRING_CALL_P5C_SEM_LIVE' in text
    assert "except Exception:" in text
    # helper retained for compatibility
    assert f"def _call_evolved_{name}(" in text

    test_file = root / "tests" / "unit" / "evolved_features" / f"test_feat_{name}.py"
    assert test_file.exists()
    test_text = test_file.read_text(encoding="utf-8")
    assert "test_wiring_semantic_entry_invokes_registry" in test_text
    ok, out = we._run_pytest(test_file)
    assert ok, out

    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "resolved"
    assert qrow["wired"] is True
    assert qrow["awaiting_external_executor"] is False

    completed = [r for r in _read_rows(ledger)
                 if r.get("status") == "wiring_task_completed" and r.get("wired")]
    assert completed and completed[0]["name"] == name
    assert completed[0]["task_id"] == task_id

    assert _md5(_PROD_LEDGER) == prod_ledger_before
    assert _md5(_PROD_QUEUE) == prod_queue_before


def test_semantic_injection_failure_after_write_rolls_back(tmp_path, monkeypatch):
    name = "p5c_sem_fail"
    root, queue, ledger, target, task_id = _setup_live(tmp_path, monkeypatch, name)
    original = target.read_bytes()

    real_run = we._run_pytest
    calls = []

    def fake_run(test_path, timeout=90, target_paths=None):
        calls.append(str(test_path))
        if len(calls) == 1:
            return True, "staged ok"
        return False, "real test failed after semantic injection"

    monkeypatch.setattr(we, "_run_pytest", fake_run)
    try:
        res = we.run_pending(max_tasks=1, root=root)
    finally:
        monkeypatch.setattr(we, "_run_pytest", real_run)

    assert len(calls) == 2, calls
    item = res["processed"][0]
    assert item["outcome"] == "failed", item
    assert "real_test_failed" in item["reason"], item
    assert target.read_bytes() == original
    rolled_text = target.read_text(encoding="utf-8")
    assert f"# P5C-SEMANTIC-WIRING: {name} " not in rolled_text
    assert f'feature_registry.call("{name}")' not in rolled_text
    assert f"_call_evolved_{name}" not in rolled_text
    test_file = root / "tests" / "unit" / "evolved_features" / f"test_feat_{name}.py"
    assert not test_file.exists()
    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"
    assert "wiring_pending" in str(qrow.get("resolution") or "")
    assert qrow["wiring_attempts"] == 1
    assert not [r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_completed" and r.get("wired")]


def test_ambiguous_entry_is_not_faked_as_wired(tmp_path, monkeypatch):
    """入口不唯一（alpha/beta 两个公开函数）时不许瞎猜入口。

    P5-C 当年期望「helper_append 之后直接判 wired」；但 P6-BT 之后
    ``_is_production_referenced`` 会把 ``_call_evolved_<name>`` 包装体整段剥掉
    （没人调用的死包装不得冒充生产接线），所以只追加包装这条路径**不可能**
    变成 wired。现在的契约是：回滚、留 pending、把尝试次数记一笔，等人工接线。
    """
    name = "p5c_ambig"
    root, queue, ledger, target, task_id = _setup_live(tmp_path, monkeypatch, name)

    ambiguous_src = (
        "# -*- coding: utf-8 -*-\n"
        "def alpha():\n    return 1\n\n"
        "def beta():\n    return 2\n"
    )
    target.write_text(ambiguous_src, encoding="utf-8")
    monkeypatch.setattr(we, "_run_pytest", lambda *a, **k: (True, "ok"))

    res = we.run_pending(max_tasks=1, root=root)
    item = res["processed"][0]
    assert item["outcome"] == "failed", item
    assert "mark_resolved_not_wired" in item["reason"], item
    assert item["wired"] is False

    # 回滚：没留下没人调用的 _call_evolved_* 包装，也没动别的代码。
    assert target.read_text(encoding="utf-8") == ambiguous_src
    assert f"_call_evolved_{name}" not in target.read_text(encoding="utf-8")

    qrow = {r["task_id"]: r for r in _read_rows(queue)}[task_id]
    assert qrow["status"] == "pending"
    assert qrow["wiring_attempts"] == 1
    assert not [r for r in _read_rows(ledger)
                if r.get("status") == "wiring_task_completed" and r.get("wired")]
