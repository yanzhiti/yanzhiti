# -*- coding: utf-8 -*-
"""P3-I: rejected/中断残留产物清理与 sweep_orphans 覆盖测试。"""

import importlib.util
import sys
import uuid
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health_p3i", Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)


def _read_rows(path: Path):
    if not path.exists():
        return []
    return [__import__("json").loads(l) for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip()]


def _write_rows(path: Path, rows):
    path.write_text("\n".join(__import__("json").dumps(r, ensure_ascii=False) for r in rows) + "\n",
                    encoding="utf-8")


def test_sweep_quarantines_rejected_only_leftover_and_keeps_registered(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    # 仅 rejected 登记的遗留文件（r7764 同形：rejected，files 缺失）
    (fdir / "feat_rejected_only_p3i.py").write_text("NAME='rejected_only_p3i'\n", encoding="utf-8")
    (tdir / "test_feat_rejected_only_p3i.py").write_text("def test_x(): pass\n", encoding="utf-8")
    # adopted 已登记文件不得误清
    (fdir / "feat_adopted_p3i.py").write_text("NAME='adopted_p3i'\n", encoding="utf-8")
    # 仅 wiring 记录的已登记能力不得误清
    (fdir / "feat_wired_only_p3i.py").write_text("NAME='wired_only_p3i'\n", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    _write_rows(ledger, [
        {"name": "rejected_only_p3i", "status": "rejected", "round": 100},
        {"name": "adopted_p3i", "status": "adopted", "round": 101},
        {"name": "wired_only_p3i", "status": "wiring", "round": 102, "wired": True},
    ])
    # dry-run 报告写 LEDGER.parent，monkeypatch 到 tmp 防止污染真实 data 目录
    monkeypatch.setattr(ff, "LEDGER", tmp_path / "data" / "ledger.jsonl")
    # 新契约（元提案 mp-f575755e42a6）：默认 dry-run，只报清单不动文件
    swept = ff.sweep_orphans(feature_dir=fdir, test_dir=tdir, ledger_path=ledger)
    assert swept == ["rejected_only_p3i"]
    assert (fdir / "feat_rejected_only_p3i.py").exists()
    assert not (fdir / "_quarantine").exists() or not any((fdir / "_quarantine").iterdir())
    assert [r for r in _read_rows(ledger) if r.get("status") == "swept"] == []
    # 显式 apply=True 才真正隔离并记账
    swept2 = ff.sweep_orphans(feature_dir=fdir, test_dir=tdir, ledger_path=ledger, apply=True)
    assert swept2 == ["rejected_only_p3i"]
    assert not (fdir / "feat_rejected_only_p3i.py").exists()
    assert (fdir / "_quarantine" / "feat_rejected_only_p3i.py").exists()
    assert (fdir / "_quarantine" / "test_feat_rejected_only_p3i.py").exists()
    assert (fdir / "feat_adopted_p3i.py").exists()
    assert (fdir / "feat_wired_only_p3i.py").exists()
    rows = _read_rows(ledger)
    swept_rows = [r for r in rows if r.get("status") == "swept"]
    assert len(swept_rows) == 1 and swept_rows[0]["name"] == "rejected_only_p3i"
    # 幂等：第二次 apply 不再动作/不重复写账本
    assert ff.sweep_orphans(feature_dir=fdir, test_dir=tdir, ledger_path=ledger, apply=True) == []
    assert len([r for r in _read_rows(ledger) if r.get("status") == "swept"]) == 1


def _patch_registry_to_dir(monkeypatch, fdir):
    from auto_evolve.engine import feature_registry as fr

    def _load(name):
        path = fdir / f"feat_{name}.py"
        if not path.exists():
            return None
        spec = importlib.util.spec_from_file_location(
            f"_p3i_tmp_feat_{name}", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fn = getattr(mod, "run", None)
        return fn if callable(fn) and getattr(mod, "CAPABILITY", "") else None

    monkeypatch.setattr(fr, "get_feature", _load)


def test_run_once_rejection_removes_or_quarantines_files(tmp_path, monkeypatch):
    import auto_evolve.engine.fitness_judge as fj

    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    monkeypatch.setattr(ff, "FEATURE_DIR", fdir)
    monkeypatch.setattr(ff, "TEST_DIR", tdir)
    _patch_registry_to_dir(monkeypatch, fdir)
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})

    class _Res:
        verdict = "REJECT"
        reason = "fitness reject demo"
        new_failures = ["tests/x.py::test_new"]
        added_capability = []
        ok = True
        pass_count = 0
        total_count = 1
        failures = ["tests/x.py::test_new"]

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)

    name = "p3i_reject_" + uuid.uuid4().hex[:6]

    class _LLM:
        def chat(self, messages, **kwargs):
            prompt = messages[0]["content"]
            if "能力发明家" in prompt:
                return __import__("json").dumps({
                    "name": name, "capability": "demo reject cleanup",
                    "rationale": "t", "signature": "run(x: int) -> int",
                    "acceptance": "run(1)==2", "consumer": "unit test",
                })
            if "可执行验收契约" in prompt:
                return __import__("json").dumps({
                    "cases": [{"args": [1], "expect": 2}, {"args": [0], "expect": 0}]})
            if "实现一个全新的独立能力模块" in prompt:
                return ("```python\n"
                        f"NAME = '{name}'\nCAPABILITY = 'demo reject cleanup'\n"
                        "CONSUMER = 'unit test'\ndef run(x: int) -> int:\n    return x * 2\n"
                        "```")
            return ""

    try:
        entry = ff.run_once(_LLM(), round_num=0)
        assert entry is not None and entry["status"] == "rejected"
        assert "真 fitness 拒绝" in entry["reason"]
        # 顶层 features/ 不保留 rejected 产物（被删除或进入 quarantine）
        assert not (fdir / f"feat_{name}.py").exists()
        assert not (tdir / f"test_feat_{name}.py").exists()
        quarantined = (fdir / "_quarantine" / f"feat_{name}.py").exists()
        assert quarantined or not (fdir / f"feat_{name}.py").exists()
        rows = _read_rows(ledger)
        assert rows[-1]["status"] == "rejected" and rows[-1]["name"] == name
    finally:
        for base in (fdir, fdir / "_quarantine", tdir, tdir / "_quarantine"):
            for fn in (f"feat_{name}.py", f"test_feat_{name}.py"):
                q = base / fn
                if q.exists():
                    q.unlink()


def test_run_once_quarantines_interrupted_leftover_before_regenerating(tmp_path, monkeypatch):
    import auto_evolve.engine.fitness_judge as fj

    fdir = tmp_path / "features"
    tdir = tmp_path / "tests"
    fdir.mkdir()
    tdir.mkdir()
    monkeypatch.setattr(ff, "FEATURE_DIR", fdir)
    monkeypatch.setattr(ff, "TEST_DIR", tdir)
    _patch_registry_to_dir(monkeypatch, fdir)
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setattr(ff, "LEDGER", ledger)
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    monkeypatch.setattr(ff, "_run_pytest", lambda *a, **k: (True, ""))
    monkeypatch.setattr(ff, "_differential_gate", lambda t, f: {
        "old_tree_failed": True, "new_tree_passed": True, "retried": False})

    class _Res:
        verdict = "ACCEPT"
        reason = "fake"
        new_failures = []
        added_capability = []
        ok = True

    class _Judge:
        def __init__(self, *a, **k):
            pass

        def evaluate(self, mode=None, baseline_fails=None):
            return _Res()

    monkeypatch.setattr(fj, "FitnessJudge", _Judge)
    name = "p3i_stale_" + uuid.uuid4().hex[:6]
    # 模拟上次被重启中断留下的顶层产物，且账本只有 rejected/无登记
    (fdir / f"feat_{name}.py").write_text("NAME = 'stale'\n", encoding="utf-8")
    (tdir / f"test_feat_{name}.py").write_text("def test_stale(): pass\n", encoding="utf-8")
    _write_rows(ledger, [{"name": name, "status": "rejected", "round": 100, "reason": "killed"}])

    class _LLM:
        def chat(self, messages, **kwargs):
            prompt = messages[0]["content"]
            if "能力发明家" in prompt:
                return __import__("json").dumps({
                    "name": name, "capability": "demo stale cleanup",
                    "rationale": "t", "signature": "run(x: int) -> int",
                    "acceptance": "run(1)==2", "consumer": "unit test",
                })
            if "可执行验收契约" in prompt:
                return __import__("json").dumps({
                    "cases": [{"args": [1], "expect": 2}, {"args": [0], "expect": 0}]})
            if "实现一个全新的独立能力模块" in prompt:
                return ("```python\n"
                        f"NAME = '{name}'\nCAPABILITY = 'demo stale cleanup'\n"
                        "CONSUMER = 'unit test'\ndef run(x: int) -> int:\n    return x * 2\n"
                        "```")
            return ""

    try:
        entry = ff.run_once(_LLM(), round_num=0)
        assert entry is not None and entry["status"] == "adopted", entry
        # 旧遗留已移入 quarantine，新产物在顶层
        assert (fdir / "_quarantine" / f"feat_{name}.py").exists()
        assert (fdir / "_quarantine" / f"test_feat_{name}.py").exists()
        assert (fdir / f"feat_{name}.py").exists()
        assert (tdir / f"test_feat_{name}.py").exists()
    finally:
        for base in (fdir, fdir / "_quarantine", tdir, tdir / "_quarantine"):
            for fn in (f"feat_{name}.py", f"test_feat_{name}.py"):
                q = base / fn
                if q.exists():
                    q.unlink()


def test_foundry_health_orphan_口径与_keep_names_一致(tmp_path):
    fdir = tmp_path / "features"
    fdir.mkdir()
    (fdir / "feat_rejected_only_p3i.py").write_text("x=1\n", encoding="utf-8")
    (fdir / "feat_wired_registered_p3i.py").write_text("x=1\n", encoding="utf-8")
    rows = [
        {"name": "rejected_only_p3i", "status": "rejected", "round": 100},
        {"name": "wired_registered_p3i", "status": "wiring", "round": 101, "wired": True},
    ]
    info = fh.check_orphan_feature_files(rows, str(fdir))
    assert info["ok"] is False
    assert info["orphans"] == ["feat_rejected_only_p3i.py"]
