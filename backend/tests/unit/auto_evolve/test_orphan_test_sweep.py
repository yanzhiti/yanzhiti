# -*- coding: utf-8 -*-
"""孤儿探针测试清扫：只有 test_feat_*.py 没有能力模块时不得永久污染 fitness。"""
import json

from auto_evolve.engine import feature_foundry as ff


def _make_ledger(path, rows=()):
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
        encoding="utf-8",
    )
    return path


def test_sweep_orphan_tests_quarantines_test_without_feature_module(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    (tdir / "conftest.py").write_text(
        'collect_ignore_glob = ["test_*.py"]\n', encoding="utf-8"
    )
    orphan = tdir / "test_feat_p1a_probe_deadbeef.py"
    orphan.write_text(
        "def test_contract_cases():\n"
        "    from auto_evolve.engine import feature_registry\n"
        "    assert feature_registry.call('p1a_probe_deadbeef', 3) == 6\n",
        encoding="utf-8",
    )
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    swept = ff.sweep_orphan_tests(fdir, tdir, ledger)

    assert swept == ["p1a_probe_deadbeef"]
    assert not orphan.exists()
    assert (tdir / "_quarantine_tests" / orphan.name).exists()
    assert (tdir / "conftest.py").exists()


def test_sweep_orphan_tests_keeps_registered_and_ledger_adopted(tmp_path):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    (fdir / "feat_real_module.py").write_text("NAME = 'real_module'\n", encoding="utf-8")
    kept_module = tdir / "test_feat_real_module.py"
    kept_adopted = tdir / "test_feat_adopted_only.py"
    kept_module.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    kept_adopted.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    ledger = _make_ledger(
        tmp_path / "ledger.jsonl",
        [{"name": "adopted_only", "status": "adopted"}],
    )

    swept = ff.sweep_orphan_tests(fdir, tdir, ledger)

    assert swept == []
    assert kept_module.exists()
    assert kept_adopted.exists()


def test_sweep_orphan_tests_respects_production_reference(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    test = tdir / "test_feat_used_in_product.py"
    test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(ff, "_is_production_referenced", lambda name: True)
    ledger = _make_ledger(tmp_path / "ledger.jsonl")

    assert ff.sweep_orphan_tests(fdir, tdir, ledger) == []
    assert test.exists()


def test_full_sweep_orphans_calls_orphan_test_sweep_but_names_filter_does_not(tmp_path, monkeypatch):
    fdir = tmp_path / "features"
    tdir = tmp_path / "evolved_features"
    fdir.mkdir()
    tdir.mkdir()
    orphan = tdir / "test_feat_probe_only.py"
    orphan.write_text("def test_x():\n    assert False\n", encoding="utf-8")
    ledger = _make_ledger(tmp_path / "ledger.jsonl")
    calls = []

    def _spy(*args, **kwargs):
        calls.append(args)
        return []

    monkeypatch.setattr(ff, "sweep_orphan_tests", _spy)
    assert ff.sweep_orphans(fdir, tdir, ledger, names=["something"]) == []
    assert calls == []
    assert ff.sweep_orphans(fdir, tdir, ledger) == []
    assert len(calls) == 1
    assert orphan.exists()  # spy 未真移动
