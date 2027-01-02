# -*- coding: utf-8 -*-
"""冻结留出基准：可执行能力注册表 / 复用记分卡稳定契约（F005 扩容）。"""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.engine import feature_registry as fr


def test_feature_file_regex_contract():
    assert fr.FEATURE_FILE_RE.match("feat_abc_123.py")
    assert not fr.FEATURE_FILE_RE.match("Feat_abc.py")
    assert not fr.FEATURE_FILE_RE.match("feat_ABC.py")
    assert not fr.FEATURE_FILE_RE.match("feature_abc.py")
    assert not fr.FEATURE_FILE_RE.match("test_feat_abc.py")


def test_module_name_contract():
    assert fr._module_name(Path("feat_x.py")) == "auto_evolve.engine.features.feat_x"


def test_family_prefix_contract():
    assert fr._family_of("p4a_fitflip") == "p4a"
    assert fr._family_of("p05_explained_02dfb") == "p05"
    assert fr._family_of("gateway_guard") == "general"
    assert fr._family_of("") == "general"


def test_audit_empty_dirs_is_zero_not_error(tmp_path):
    card = fr.audit_features(feature_dir=tmp_path / "f", engine_dir=tmp_path / "e")
    assert card["total"] == 0
    assert card["consumed"] == 0
    assert card["reuse_ratio"] == 0.0
    assert card["unconsumed"] == []


def test_audit_excludes_quarantine_and_counts_consumption(tmp_path):
    fdir = tmp_path / "features"
    edir = tmp_path / "engine"
    qdir = fdir / "_quarantine"
    qdir.mkdir(parents=True)
    edir.mkdir()
    (fdir / "feat_used_cap.py").write_text("NAME = 'used_cap'\n", encoding="utf-8")
    (fdir / "feat_lonely_cap.py").write_text("NAME = 'lonely_cap'\n", encoding="utf-8")
    (fdir / "not_a_feature.py").write_text("X = 1\n", encoding="utf-8")
    (qdir / "feat_quarantined.py").write_text("NAME = 'quarantined'\n", encoding="utf-8")
    (edir / "consumer.py").write_text(
        'feature_registry.call("used_cap", 1)\n', encoding="utf-8",
    )
    card = fr.audit_features(feature_dir=fdir, engine_dir=edir)
    assert card["total"] == 2
    assert card["consumed"] == 1
    assert card["reuse_ratio"] == 0.5
    assert card["unconsumed"] == ["lonely_cap"]
    assert card["consumed_by"]["used_cap"] == ["consumer.py"]
    assert card["quarantine_files"] == 1
    assert card["details"]["used_cap"]["family"] == "general"
    assert card["details"]["lonely_cap"]["last_referenced_at"] == ""


def test_reuse_scorecard_writes_json(tmp_path):
    fdir = tmp_path / "features"
    fdir.mkdir()
    (fdir / "feat_demo.py").write_text("NAME = 'demo'\n", encoding="utf-8")
    out = tmp_path / "data"
    card = fr.reuse_scorecard(data_dir=out, feature_dir=fdir,
                              engine_dir=tmp_path / "empty_engine")
    saved = json.loads((out / "feature_reuse_scorecard.json").read_text(encoding="utf-8"))
    assert saved["total"] == card["total"] == 1
    assert saved["unconsumed"] == ["demo"]


def test_discover_features_skips_non_whitelisted_files(tmp_path, monkeypatch):
    (tmp_path / "feat_ok.py").write_text("", encoding="utf-8")
    (tmp_path / "helper.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(fr, "FEATURE_DIR", tmp_path)
    # feat_ok 因不在包内无法导入 → 跳过且不崩溃；helper 不匹配白名单 → 跳过
    assert fr.discover_features() == {}


def test_describe_features_shape(monkeypatch):
    monkeypatch.setattr(fr, "discover_features", lambda: {
        "alpha": {"name": "alpha", "capability": "cap-a", "family": "general"},
    })
    out = fr.describe_features()
    assert out == [{"name": "alpha", "capability": "cap-a"}]


def test_audit_report_has_required_keys(tmp_path):
    card = fr.audit_features(feature_dir=tmp_path / "f", engine_dir=tmp_path / "e")
    assert {
        "generated_at", "total", "consumed", "reuse_ratio", "unconsumed",
        "consumed_by", "families", "quarantine_files", "details",
    } <= set(card)


def test_family_counts_sum_matches_total(tmp_path):
    fdir = tmp_path / "features"
    fdir.mkdir()
    for name in ("p1a_one", "p1a_two", "p2b_three", "plain_four"):
        (fdir / f"feat_{name}.py").write_text(f"NAME = '{name}'\n", encoding="utf-8")
    card = fr.audit_features(feature_dir=fdir, engine_dir=tmp_path / "e")
    assert sum(v["total"] for v in card["families"].values()) == card["total"] == 4
    assert card["families"]["p1a"]["total"] == 2
