# -*- coding: utf-8 -*-
"""P1-C：能力档案污染隔离、并发合并不丢条目、多样性告警条件回归。"""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.engine import feature_archive as fa
from auto_evolve.engine.feature_archive import FeatureArchive


def _spec(name, domain="engine", mechanism="filter",
          target="auto_evolve/engine/llm_rsi.py"):
    return {"name": name, "domain": domain, "mechanism": mechanism,
            "target_module": target, "capability": "demo capability"}


class _ProductLLM:
    def chat(self, messages, **kwargs):
        return json.dumps({
            "name": "product_cap_p1c", "capability": "产品域可观测能力",
            "rationale": "t", "signature": "run(x: int) -> int",
            "acceptance": "run(1)==1", "consumer": "core/processor.py 调用",
            "domain": "product", "mechanism": "extract",
            "target_module": "core/processor.py",
        })


def test_pollution_isolated_to_temp_path(tmp_path, monkeypatch):
    """提案/测试只写临时档案，真实 data/feature_archive.json 字节不变。"""
    real = Path(fa.ARCHIVE_PATH)
    before = real.read_bytes()

    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    from auto_evolve.engine.feature_proposal import propose_feature

    spec = propose_feature(_ProductLLM(), round_num=101)
    assert spec and spec["name"] == "product_cap_p1c"
    tmp = json.loads((tmp_path / "archive.json").read_text(encoding="utf-8"))
    assert "product_cap_p1c" in tmp["entries"]
    assert tmp["entries"]["product_cap_p1c"]["round"] == 101
    assert real.read_bytes() == before


def test_concurrent_merge_keeps_all_entries(tmp_path):
    """两个实例各自基于旧快照写入，合并后两条都在，不互相覆盖。"""
    path = tmp_path / "a.json"
    seed = FeatureArchive(path)
    seed.record("e0", _spec("e0"), status="wired")

    a = FeatureArchive(path)
    b = FeatureArchive(path)
    a.record("e1", _spec("e1", "engine", "filter"))
    b.record("e2", _spec("e2", "product", "extract", "core/processor.py"))
    a.record("e3", _spec("e3", "infra", "route", "scripts/run.py"))

    stored = json.loads(path.read_text(encoding="utf-8"))
    assert {"e0", "e1", "e2", "e3"} <= set(stored["entries"])
    assert FeatureArchive(path).stats()["domains"] == 3


def test_product_entry_survives_next_instance(tmp_path):
    """product 条目写入后下一轮（新实例）仍在，且 round 被保留。"""
    path = tmp_path / "a.json"
    FeatureArchive(path).record(
        "p_cap", _spec("p_cap", "product", "extract", "core/processor.py"),
        round_num=42)
    again = FeatureArchive(path)
    entry = again._state["entries"]["p_cap"]
    assert entry["domain"] == "product" and entry["round"] == 42
    assert "product" in {e["domain"] for e in again._state["entries"].values()}


def test_migration_keeps_true_domain(tmp_path):
    """岛屿迁移只改 island，不改 domain，domains 不因迁移坍缩。"""
    path = tmp_path / "a.json"
    a = FeatureArchive(path)
    a.record("e1", _spec("e1", "engine", "filter"), status="wired")
    a.record("p1", _spec("p1", "product", "extract", "core/processor.py"))
    assert a.maybe_migrate(5, seed=1) is not None
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["entries"]["e1"]["domain"] == "engine"
    assert stored["entries"]["p1"]["domain"] == "product"
    assert a.stats()["domains"] == 2


def test_reconcile_fixes_domain_pollution(tmp_path):
    """历史迁移把 domain 写成岛屿名后，reconcile 按 target_module 修回。"""
    path = tmp_path / "a.json"
    a = FeatureArchive(path)
    a.record("eng", _spec("eng", "engine", "filter"), status="wired")
    a._state["entries"]["eng"]["domain"] = "product"
    a._state["entries"]["eng"]["cell"] = "product|filter|wired"
    a._save()
    assert a.reconcile_domains() == 1
    assert a._state["entries"]["eng"]["domain"] == "engine"
    assert FeatureArchive(path).stats()["domains"] == 1


def test_diversity_warns_only_on_real_entry_loss(tmp_path, caplog):
    """迁移/域名重分类不告警；条目真的消失才告警。"""
    path = tmp_path / "a.json"
    a = FeatureArchive(path)
    a.record("e1", _spec("e1", "engine", "filter"), status="wired")
    a.record("p1", _spec("p1", "product", "extract", "core/processor.py"))
    with caplog.at_level("WARNING"):
        assert a.observe_diversity() is True

    # 迁移把 p1 从 product 岛移到 engine 岛：domains 2->1，但条目没丢
    a._state["entries"]["p1"]["domain"] = "engine"
    a._state["entries"]["p1"]["island"] = "engine"
    a._state["entries"]["p1"]["cell"] = "engine|extract|unwired"
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert a.observe_diversity() is True
    assert not [r for r in caplog.records if "diversity regression" in r.message]

    # 真正删掉一条历史条目 -> 告警
    a._state["entries"].pop("p1")
    caplog.clear()
    with caplog.at_level("WARNING"):
        assert a.observe_diversity() is False
    assert any("diversity regression" in r.message and "p1" in r.message
               for r in caplog.records)
