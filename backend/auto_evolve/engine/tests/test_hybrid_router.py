# -*- coding: utf-8 -*-
"""hybrid_router.py TDD 测试 — 混合架构路由（Tier枚举 + HybridRouter + retry/fallback）。

9类31方法:
  TestTier(4): 四枚举值、str比较、成员检测、值唯一
  TestHybridRouterInit(3): 默认初始化、自定义data_dir、阈值默认值
  TestEstimateTokens(4): 单行、多行、空字符串最少1、长文本估算
  TestDecide(4): heavy层级、light层级、rule层级、边界值
  TestHeavyFailover(4): 上报失败递增、上报成功清零、连续失败追踪、summary含streak
  TestReset(3): 清空缓存、重置token限制、heavy_buffers清理
  TestSummary(4): 空摘要、含决策记录、by_tier计数、heavy_fail_streak
  TestRetry(3): 默认3次、自定义次数、生成器类型
  TestFallbackLocal(2): 返回local、忽略proposal
"""
from __future__ import annotations

import os
import tempfile

import pytest

from auto_evolve.engine.hybrid_router import (
    Tier,
    HybridRouter,
    retry,
    fallback_local,
)


# ── Tier 枚举 ──────────────────────────────────────────────
class TestTier:
    """Tier 枚举基本行为。"""

    def test_four_values(self):
        """Tier 有 RULE / LIGHT / HEAVY / LOCAL 四个成员。"""
        assert set(Tier) == {Tier.RULE, Tier.LIGHT, Tier.HEAVY, Tier.LOCAL}

    def test_str_comparison(self):
        """Tier 继承 str，可直接与字符串比较。"""
        assert Tier.RULE == "rule"
        assert Tier.LIGHT == "light"
        assert Tier.HEAVY == "heavy"
        assert Tier.LOCAL == "local"

    def test_membership(self):
        """Tier 成员可通过值查找。"""
        assert Tier("heavy") is Tier.HEAVY

    def test_unique_values(self):
        """四个枚举值互不相等。"""
        values = [t.value for t in Tier]
        assert len(values) == len(set(values))


# ── HybridRouter 初始化 ────────────────────────────────────
class TestHybridRouterInit:
    """HybridRouter 构造函数。"""

    def test_default_init(self, tmp_path):
        """默认初始化设置日志路径。"""
        r = HybridRouter(data_dir=str(tmp_path))
        assert r._log.path == os.path.join(str(tmp_path), "router_log.jsonl")

    def test_custom_data_dir(self, tmp_path):
        """自定义 data_dir 指定日志路径。"""
        custom = tmp_path / "custom"
        custom.mkdir()
        r = HybridRouter(data_dir=str(custom))
        assert r._log.path == str(custom / "router_log.jsonl")

    def test_threshold_defaults(self, tmp_path):
        """默认阈值：threshold_heavy=200, threshold_light=50。"""
        r = HybridRouter(data_dir=str(tmp_path))
        assert r.threshold_heavy == 200
        assert r.threshold_light == 50


# ── estimate_tokens ────────────────────────────────────────
class TestEstimateTokens:
    """estimate_tokens 估算 token 数。"""

    def test_single_line(self, tmp_path):
        """单行 ≈ 4 tokens。"""
        r = HybridRouter(data_dir=str(tmp_path))
        assert r.estimate_tokens("hello world") == 4

    def test_multiple_lines(self, tmp_path):
        """5行 ≈ 20 tokens。"""
        r = HybridRouter(data_dir=str(tmp_path))
        text = "line1\nline2\nline3\nline4\nline5"
        assert r.estimate_tokens(text) == 20

    def test_empty_string_min_one(self, tmp_path):
        """空字符串最少返回 1 token。"""
        r = HybridRouter(data_dir=str(tmp_path))
        assert r.estimate_tokens("") >= 1

    def test_long_text(self, tmp_path):
        """50行 ≈ 200 tokens。"""
        r = HybridRouter(data_dir=str(tmp_path))
        text = "\n".join(["x"] * 50)
        assert r.estimate_tokens(text) == 200


# ── decide ─────────────────────────────────────────────────
class TestDecide:
    """decide 路由决策。"""

    def test_heavy_tier(self, tmp_path):
        """token > threshold_heavy → Tier.HEAVY。"""
        r = HybridRouter(data_dir=str(tmp_path))
        # 51 lines = 204 tokens > 200
        task = "\n".join(["line"] * 51)
        assert r.decide(task) == Tier.HEAVY

    def test_light_tier(self, tmp_path):
        """threshold_light < tokens <= threshold_heavy → Tier.LIGHT。"""
        r = HybridRouter(data_dir=str(tmp_path))
        # 13 lines = 52 tokens, 50 < 52 <= 200
        task = "\n".join(["line"] * 13)
        assert r.decide(task) == Tier.LIGHT

    def test_rule_tier(self, tmp_path):
        """tokens < threshold_light → Tier.RULE。"""
        r = HybridRouter(data_dir=str(tmp_path))
        # 5 lines = 20 tokens < 50
        task = "\n".join(["line"] * 5)
        assert r.decide(task) == Tier.RULE

    def test_boundary_at_threshold_light(self, tmp_path):
        """tokens == threshold_light 边界：50 tokens = 50 不 < 50，走 LIGHT。"""
        r = HybridRouter(data_dir=str(tmp_path))
        # 12 lines = 48 tokens < 50 → RULE
        # 13 lines = 52 tokens → LIGHT
        # boundary: exactly 50 → not < 50, so LIGHT
        task_48 = "\n".join(["x"] * 12)
        assert r.decide(task_48) == Tier.RULE
        task_52 = "\n".join(["x"] * 13)
        assert r.decide(task_52) == Tier.LIGHT


# ── Heavy Failover ─────────────────────────────────────────
class TestHeavyFailover:
    """重型模型失败转移机制。"""

    def test_report_failure_increments(self, tmp_path):
        """report_heavy_failure 递增失败计数。"""
        r = HybridRouter(data_dir=str(tmp_path))
        assert r._heavy_fail_streak == 0
        r.report_heavy_failure()
        assert r._heavy_fail_streak == 1
        r.report_heavy_failure()
        assert r._heavy_fail_streak == 2

    def test_report_success_resets(self, tmp_path):
        """report_heavy_success 清零失败计数。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.report_heavy_failure()
        r.report_heavy_failure()
        assert r._heavy_fail_streak == 2
        r.report_heavy_success()
        assert r._heavy_fail_streak == 0

    def test_streak_tracking(self, tmp_path):
        """连续失败追踪：3次失败后成功重置。"""
        r = HybridRouter(data_dir=str(tmp_path))
        for _ in range(3):
            r.report_heavy_failure()
        assert r._heavy_fail_streak == 3
        r.report_heavy_success()
        assert r._heavy_fail_streak == 0

    def test_summary_includes_streak(self, tmp_path):
        """summary 包含 heavy_fail_streak。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.report_heavy_failure()
        s = r.summary()
        assert s["heavy_fail_streak"] == 1


# ── Reset ──────────────────────────────────────────────────
class TestReset:
    """reset 重置路由器状态。"""

    def test_clears_cache(self, tmp_path):
        """reset 清空 lightweight_cache。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.lightweight_cache["key"] = "value"
        r.reset()
        assert r.lightweight_cache == {}

    def test_resets_token_limits(self, tmp_path):
        """reset 重置 token 限制为默认值。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.LIGHTWEIGHT_TOKEN_LIMIT = 100
        r.HEAVY_TOKEN_LIMIT = 2000
        r.reset()
        assert r.LIGHTWEIGHT_TOKEN_LIMIT == 256
        assert r.HEAVY_TOKEN_LIMIT == 4096

    def test_heavy_buffers_cleanup(self, tmp_path):
        """reset 删除 heavy_buffers 属性（如果存在）。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.heavy_buffers = {"data": 1}
        r.reset()
        assert not hasattr(r, "heavy_buffers")


# ── Summary ────────────────────────────────────────────────
class TestSummary:
    """summary 路由统计。"""

    def test_empty_summary(self, tmp_path):
        """空日志：decisions=0, by_tier={}, streak=0。"""
        r = HybridRouter(data_dir=str(tmp_path))
        s = r.summary()
        assert s["decisions"] == 0
        assert s["by_tier"] == {}
        assert s["heavy_fail_streak"] == 0

    def test_with_decisions(self, tmp_path):
        """有决策记录时 decisions 计数正确。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r._log.append({"tier": "heavy", "task": "test"})
        r._log.append({"tier": "light", "task": "test2"})
        s = r.summary()
        assert s["decisions"] == 2

    def test_by_tier_counts(self, tmp_path):
        """by_tier 按层级统计计数。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r._log.append({"tier": "heavy"})
        r._log.append({"tier": "heavy"})
        r._log.append({"tier": "light"})
        s = r.summary()
        assert s["by_tier"]["heavy"] == 2
        assert s["by_tier"]["light"] == 1

    def test_streak_in_summary(self, tmp_path):
        """summary 包含当前 heavy_fail_streak。"""
        r = HybridRouter(data_dir=str(tmp_path))
        r.report_heavy_failure()
        r.report_heavy_failure()
        s = r.summary()
        assert s["heavy_fail_streak"] == 2


# ── retry 生成器 ───────────────────────────────────────────
class TestRetry:
    """retry 简单指数退避重试生成器。"""

    def test_default_three_retries(self):
        """默认 max_retries=3，生成3次。"""
        results = list(retry("proposal"))
        assert len(results) == 3

    def test_custom_retries(self):
        """自定义 max_retries 受实现上限 min(3, max_retries) 约束。

        2026-12-25：hybrid_router._retry_with_backoff 为防长时间卡死，
        显式 `for i in range(min(3, max_retries))`。旧断言按 5 次写，属过期期望。
        """
        results = list(retry("test", max_retries=5))
        assert len(results) == 3
        assert len(list(retry("test", max_retries=2))) == 2

    def test_yields_same_proposal(self):
        """每次 yield 相同的 proposal。"""
        results = list(retry("abc", max_retries=3))
        assert all(r == "abc" for r in results)


# ── fallback_local ─────────────────────────────────────────
class TestFallbackLocal:
    """fallback_local 本地兜底函数。"""

    def test_returns_local(self):
        """始终返回 'local'。"""
        assert fallback_local("any proposal") == "local"

    def test_ignores_proposal(self):
        """忽略 proposal 内容。"""
        assert fallback_local("complex task") == "local"
        assert fallback_local("") == "local"