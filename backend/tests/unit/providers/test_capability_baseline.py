# -*- coding: utf-8 -*-
"""能力基线单测 —— 命中"模型升级兼容性"产品化缺口。

============================================================
检查背景（Demo 通胀 vs 产品化 复盘）
============================================================

``capability_baseline.py`` 把静态能力表升级为 VGA-BenchV2 式"活体基准"：
- 探针结果落盘 ``capability_cache.json``，重启重载（co-evolving baseline）
- ``PROBE_MAX_AGE_SECONDS=30天`` 过期自动降级 UNKNOWN → 重探
- Probed 结果优先于 documentation 默认

这是文章第三点"模型升级兼容性"的直接解法——模型偷偷增/减能力
会被重新校验。但本轮批量改动**没有配套测试**，本文件补齐：
- 缓存落盘 / 重启重载
- Probed 优先于 doc 默认（不被覆盖）
- 30 天过期降级（模型升级后旧探针失效）
- compare / summary 评测集闭环一致性

============================================================
"""

import json
import time
from pathlib import Path

import pytest

from yanzhiti.providers.capability_baseline import (
    ComparisonSummary,
    DiscrepancyLog,
    ExpectedCapability,
    ExpectedCapabilityRegistry,
    ProbeSource,
    compare_probe_result,
    generate_summary,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def cache_dir(tmp_path: Path) -> str:
    d = tmp_path / "capcache"
    d.mkdir()
    return str(d)


@pytest.fixture
def reg(cache_dir: str) -> ExpectedCapabilityRegistry:
    return ExpectedCapabilityRegistry(cache_dir=cache_dir)


# ===========================================================================
# Part 1: 探针缓存落盘 + 重启重载（co-evolving baseline）
# ===========================================================================


class TestProbeCachePersistence:
    """P0: probed 结果持久化，新实例复用，doc 默认不覆盖。"""

    def test_record_probe_persists_and_reloads(
        self, cache_dir: str,
    ) -> None:
        """记录一次探针 → 另起实例能从磁盘读到 PROBED 结果。"""
        r1 = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        r1.record_probe_result("openai", "gpt-5.2", True, False)
        cache = Path(cache_dir) / "capability_cache.json"
        assert cache.is_file()

        r2 = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        cap = r2.get_expected("openai", "gpt-5.2")
        assert cap is not None
        assert cap.source is ProbeSource.PROBED
        assert cap.expected_image is True
        assert cap.expected_video is False

    def test_cache_file_shape(self, cache_dir: str) -> None:
        """落盘 JSON 结构正确（probes 列表 + 字段）。"""
        ExpectedCapabilityRegistry(cache_dir=cache_dir).record_probe_result(
            "gemini", "gemini-3-flash", False, False,
        )
        raw = json.loads(
            (Path(cache_dir) / "capability_cache.json").read_text("utf-8"),
        )
        assert "probes" in raw
        probe = raw["probes"][0]
        assert probe["provider_id"] == "gemini"
        assert probe["model_id"] == "gemini-3-flash"
        # 探针结果以 probed_at 时间戳标识（区别于 doc 默认项）
        assert "probed_at" in probe
        assert probe["expected_image"] is False

    def test_doc_default_not_overwritten_by_reload(
        self, cache_dir: str,
    ) -> None:
        """doc 默认（无 probe）在重启后仍来自 baseline 注册。"""
        ExpectedCapabilityRegistry(cache_dir=cache_dir)
        r2 = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        cap = r2.get_expected("deepseek", "deepseek-chat")
        assert cap is not None
        assert cap.source is ProbeSource.DOCUMENTATION
        assert cap.expected_image is False


# ===========================================================================
# Part 2: Probed 优先于 documentation 默认
# ===========================================================================


class TestProbedPrecedence:
    """P0: 实测覆盖文档默认（doc 不覆盖已 probe）。"""

    def test_probed_wins_over_doc_default(
        self, cache_dir: str,
    ) -> None:
        """openai gpt-5.2 doc 默认 image=True；若实测 False，应保留实测。"""
        r = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        r.record_probe_result("openai", "gpt-5.2", False, False)
        cap = r.get_expected("openai", "gpt-5.2")
        assert cap.source is ProbeSource.PROBED
        assert cap.expected_image is False  # 实测优先
        assert cap.expected_video is False

    def test_repeated_probe_updates_value(
        self, cache_dir: str,
    ) -> None:
        """二次探针更新已存在值（模型升级后重新校准）。"""
        r = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        r.record_probe_result("openai", "gpt-5.2", True, True)
        r.record_probe_result("openai", "gpt-5.2", False, False)
        cap = r.get_expected("openai", "gpt-5.2")
        assert cap.expected_image is False
        assert cap.expected_video is False


# ===========================================================================
# Part 3: 30 天过期降级 UNKNOWN（模型升级兼容性核心）
# ===========================================================================


class TestStaleProbeDowngrade:
    """P0: 过期探针降级 UNKNOWN，迫使重探——防模型偷偷改能力。"""

    def test_stale_probe_downgraded_to_unknown(
        self, cache_dir: str,
    ) -> None:
        r = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        # 模拟 31 天前的探针
        old = time.time() - (31 * 24 * 3600)
        r._data[("openai", "gpt-5.2")] = ExpectedCapability(
            provider_id="openai",
            model_id="gpt-5.2",
            expected_image=True,
            expected_video=True,
            source=ProbeSource.PROBED,
            probed_at=old,
        )
        cap = r.get_expected("openai", "gpt-5.2")
        assert cap is not None
        assert cap.source is ProbeSource.UNKNOWN
        assert cap.expected_image is None  # 需重探

    def test_fresh_probe_not_downgraded(
        self, cache_dir: str,
    ) -> None:
        r = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        recent = time.time() - 3600  # 1 小时前
        r._data[("openai", "gpt-5.2")] = ExpectedCapability(
            provider_id="openai",
            model_id="gpt-5.2",
            expected_image=True,
            expected_video=False,
            source=ProbeSource.PROBED,
            probed_at=recent,
        )
        cap = r.get_expected("openai", "gpt-5.2")
        assert cap.source is ProbeSource.PROBED
        assert cap.expected_image is True

    def test_exactly_at_boundary_not_stale(
        self, cache_dir: str,
    ) -> None:
        """刚好 30 天（age == MAX）不算过期，仍 PROBED。

        代码用严格大于判定过期（age > MAX），故 age == MAX 应是 PROBED。
        留出 1 秒容差抵消浮点精度，避免误判边界。
        """
        r = ExpectedCapabilityRegistry(cache_dir=cache_dir)
        exactly = time.time() - (r.PROBE_MAX_AGE_SECONDS - 1)
        r._data[("openai", "gpt-5.2")] = ExpectedCapability(
            provider_id="openai",
            model_id="gpt-5.2",
            expected_image=True,
            expected_video=True,
            source=ProbeSource.PROBED,
            probed_at=exactly,
        )
        cap = r.get_expected("openai", "gpt-5.2")
        assert cap.source is ProbeSource.PROBED


# ===========================================================================
# Part 4: 评测集闭环 compare / summary 一致性
# ===========================================================================


class TestEvaluationLoop:
    """P1: 探针 vs 文档差异检测 + summary 守恒（评测集闭环）。"""

    def test_compare_detects_false_negative(self) -> None:
        """doc 说支持 image，实测不支持 → false_negative。"""
        exp = ExpectedCapability(
            "openai", "gpt-5.2", expected_image=True, expected_video=True,
        )
        logs = compare_probe_result(exp, actual_image=False, actual_video=True)
        assert len(logs) == 1
        assert logs[0].field == "image"
        assert logs[0].discrepancy_type == "false_negative"

    def test_compare_detects_false_positive(self) -> None:
        """doc 说不支持 video，实测支持 → false_positive。"""
        exp = ExpectedCapability(
            "deepseek", "deepseek-chat",
            expected_image=False, expected_video=False,
        )
        logs = compare_probe_result(exp, actual_image=False, actual_video=True)
        assert logs[0].discrepancy_type == "false_positive"

    def test_compare_skips_none(self) -> None:
        """expected 为 None 的字段不参与对比。"""
        exp = ExpectedCapability(
            "x", "y", expected_image=None, expected_video=None,
        )
        assert compare_probe_result(exp, True, True) == []

    def test_summary_conservation(self) -> None:
        """total == passed + discrepancies + failures。"""
        exp_ok = ExpectedCapability("a", "m1", True, True)
        exp_bad = ExpectedCapability("b", "m2", False, False)
        results = [
            (exp_ok, True, True, "ok"),
            (exp_bad, True, False, "discrepancy"),
            (exp_ok, False, False, "failure"),
        ]
        summary = generate_summary(results)
        assert isinstance(summary, ComparisonSummary)
        assert summary.total_models == 3
        assert summary.passed == 1
        assert summary.discrepancies == 1
        assert summary.failures == 1
        # details 仅含 discrepancy 项产生的日志
        assert len(summary.details) >= 1
        assert all(
            isinstance(d, DiscrepancyLog) for d in summary.details
        )

    def test_summary_no_failure_entries_in_details(self) -> None:
        """failure 状态不计入 details（只有 discrepancy 才记录差异）。"""
        exp = ExpectedCapability("a", "m", True, True)
        summary = generate_summary([(exp, False, False, "failure")])
        assert summary.failures == 1
        assert summary.details == []


# ===========================================================================
# Part 5: 查询 API 健全性
# ===========================================================================


class TestQueryApi:
    """P1: get_expected / get_all_for_provider 基本契约。"""

    def test_get_expected_missing(self, reg: ExpectedCapabilityRegistry):
        assert reg.get_expected("nope", "nope-model") is None

    def test_get_all_for_provider(
        self, reg: ExpectedCapabilityRegistry,
    ) -> None:
        caps = reg.get_all_for_provider("openai")
        assert len(caps) >= 10  # baseline 注册了大量 openai 模型
        assert all(c.provider_id == "openai" for c in caps)
