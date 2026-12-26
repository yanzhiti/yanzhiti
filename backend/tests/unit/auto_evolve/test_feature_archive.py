# -*- coding: utf-8 -*-
"""FeatureArchive / 能力档案（MAP-Elites + 岛屿 + 配额）回归测试。"""
from __future__ import annotations

import json

from auto_evolve.engine.feature_archive import (
    FeatureArchive,
    PRODUCT_MODULES,
    classify_domain,
)


def _spec(name, domain="engine", mechanism="filter", target="auto_evolve/engine/llm_rsi.py"):
    return {"name": name, "domain": domain, "mechanism": mechanism,
            "target_module": target, "capability": "demo capability"}


def test_grid_classification_and_stats(tmp_path):
    a = FeatureArchive(tmp_path / "a.json")
    a.record("c1", _spec("c1", "engine", "filter"), status="wired")
    a.record("c2", _spec("c2", "product", "extract", "core/processor.py"))
    a.record("c3", _spec("c3", "infra", "route", "scripts/run.py"))
    a.record("c4", _spec("c4", "bogus", "bogus", "core/analyzer.py"), status="wired")
    s = a.stats()
    assert s["cells"] == 4
    assert s["domains"] == 3
    assert s["islands"] == 3
    # 非法 domain 按 target 归类为 product；非法 mechanism 归 extract
    entry = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))["entries"]["c4"]
    assert entry["domain"] == "product" and entry["mechanism"] == "extract"
    assert classify_domain("core/processor.py") == "product"
    assert classify_domain("auto_evolve/engine/x.py") == "engine"
    assert classify_domain("deploy/x.py") == "infra"


def test_island_sampling_is_deterministic(tmp_path):
    a = FeatureArchive(tmp_path / "a.json")
    for i in range(4):
        a.record("p%d" % i, _spec("p%d" % i, "product", "extract", "core/processor.py"))
    first = a.sample(island="product", seed=7)
    second = a.sample(island="product", seed=7)
    assert first and second and first["name"] == second["name"]
    assert first["island"] == "product"


def test_migration_every_five_rounds(tmp_path):
    def _build(path):
        a = FeatureArchive(path)
        a.record("e1", _spec("e1", "engine", "filter"), status="wired")
        a.record("p1", _spec("p1", "product", "extract", "core/processor.py"))
        return a

    a = _build(tmp_path / "a.json")
    assert a.maybe_migrate(4, seed=1) is None
    first = a.maybe_migrate(5, seed=1)
    assert first is not None and first["picked"] in ("e1", "p1")
    b = _build(tmp_path / "b.json")
    second = b.maybe_migrate(5, seed=1)
    assert second == first  # 同种子同轮可复现
    stored = json.loads((tmp_path / "a.json").read_text(encoding="utf-8"))
    assert stored["migrations"][-1]["round"] == 5


def test_diversity_regression_warns(tmp_path, caplog):
    a = FeatureArchive(tmp_path / "a.json")
    a.record("e1", _spec("e1", "engine"), status="wired")
    a.record("p1", _spec("p1", "product", "extract", "core/processor.py"))
    with caplog.at_level("WARNING"):
        assert a.observe_diversity() is True
    assert not [r for r in caplog.records if "diversity regression" in r.message]
    # 人为删掉 product 条目 → cells/domains 回退（直接改内存，模拟历史收缩）
    a._state["entries"].pop("p1")
    with caplog.at_level("WARNING"):
        assert a.observe_diversity() is False
    assert any("diversity regression" in r.message for r in caplog.records)


def test_log_stats_line_is_greppable(tmp_path, caplog):
    a = FeatureArchive(tmp_path / "a.json")
    a.record("e1", _spec("e1"), status="wired")
    with caplog.at_level("INFO"):
        s = a.log_stats()
    assert s["cells"] == 1
    assert any("[FeatureArchive] cells=1 domains=1 islands=1 quota_missed=0"
               in r.message for r in caplog.records)


class _QuotaLLM:
    """前两次返回 engine，配额轮返回 product（真实产品文件）。"""
    def __init__(self):
        self.calls = 0

    def chat(self, messages, **kwargs):
        prompt = messages[0]["content"]
        product = "本轮配额" in prompt
        idx = self.calls
        self.calls += 1
        target = "core/processor.py" if product else "auto_evolve/engine/llm_rsi.py"
        return json.dumps({
            "name": "quota_cap_%d" % idx,
            "capability": "演示配额能力",
            "rationale": "t", "signature": "run(x: int) -> int",
            "acceptance": "run(1)==1", "consumer": "core/processor.py 调用",
            "domain": "product" if product else "engine",
            "mechanism": "extract" if product else "filter",
            "target_module": target,
        })


def test_quota_forces_product_after_two_non_product(tmp_path, monkeypatch):
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    from auto_evolve.engine.feature_proposal import propose_feature

    llm = _QuotaLLM()
    specs = [propose_feature(llm) for _ in range(3)]
    assert all(specs)
    assert [s["domain"] for s in specs[:2]] == ["engine", "engine"]
    assert specs[2]["domain"] == "product"
    assert specs[2]["target_module"] in PRODUCT_MODULES
    from pathlib import Path
    root = Path(__file__).resolve().parents[3]
    assert (root / specs[2]["target_module"]).exists(), specs[2]["target_module"]


class _EngineOnlyLLM:
    def __init__(self):
        self.i = 0

    def chat(self, messages, **kwargs):
        idx = self.i
        self.i += 1
        return json.dumps({
            "name": "engine_cap_%d" % idx, "capability": "引擎内演示能力",
            "rationale": "t", "signature": "run(x: int) -> int",
            "acceptance": "run(1)==1", "consumer": "auto_evolve/engine/llm_rsi.py",
            "domain": "engine", "mechanism": "route",
            "target_module": "auto_evolve/engine/llm_rsi.py",
        })


def test_quota_missed_is_accounted_and_compensated(tmp_path, monkeypatch):
    monkeypatch.setenv("YZT_FEATURE_ARCHIVE", str(tmp_path / "archive.json"))
    from auto_evolve.engine.feature_proposal import propose_feature

    llm = _EngineOnlyLLM()
    specs = [propose_feature(llm) for _ in range(3)]
    assert specs[2]["quota_missed"] is True
    assert specs[2]["domain"] == "engine"
    stats = FeatureArchive().stats()
    assert stats["quota_missed"] >= 1
    # 下一次仍优先补偿（since_product 继续升高）
    assert FeatureArchive().quota_due() is True
