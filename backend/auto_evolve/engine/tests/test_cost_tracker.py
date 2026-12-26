# -*- coding: utf-8 -*-
"""CostTracker / CostRecord TDD 测试。"""
from __future__ import annotations

import pytest

from auto_evolve.engine.cost_tracker import CostRecord, CostTracker


# ─── CostRecord 数据类 ───


class TestCostRecord:
    """CostRecord 默认值测试。"""

    def test_default_values(self):
        """默认值正确。"""
        r = CostRecord()
        assert r.model == ""
        assert r.prompt_tokens == 0
        assert r.completion_tokens == 0
        assert r.latency_ms == 0.0
        assert r.cost_usd == 0.0
        assert r.source == ""
        assert r.timestamp != ""  # auto-generated

    def test_custom_values(self):
        """自定义值正确赋值。"""
        r = CostRecord(
            model="gpt-4o",
            prompt_tokens=100,
            completion_tokens=50,
            latency_ms=1200.0,
            cost_usd=0.005,
            source="rsi",
        )
        assert r.model == "gpt-4o"
        assert r.prompt_tokens == 100
        assert r.completion_tokens == 50
        assert r.latency_ms == 1200.0
        assert r.cost_usd == 0.005
        assert r.source == "rsi"


# ─── CostTracker.record ───


class TestCostTrackerRecord:
    """CostTracker record 方法测试。"""

    def test_record_basic(self):
        """基本记录调用。"""
        ct = CostTracker()
        ct.record(model="gpt-4o", prompt_tokens=100, completion_tokens=50,
                   latency_ms=500.0, source="rsi")
        assert len(ct._records) == 1
        assert ct._records[0].model == "gpt-4o"
        assert ct._records[0].prompt_tokens == 100
        assert ct._records[0].source == "rsi"

    def test_record_uses_model_name_default(self):
        """未传 model 时使用 self.model_name。"""
        ct = CostTracker(model_name="deepseek")
        ct.record(prompt_tokens=50)
        assert ct._records[0].model == "deepseek"

    def test_record_auto_estimates_cost(self):
        """未传 cost 时自动估算。"""
        ct = CostTracker(model_name="gpt-4o")
        ct.record(prompt_tokens=1000)
        assert ct._records[0].cost_usd > 0

    def test_record_explicit_cost_overrides_estimate(self):
        """显式 cost 不被估算覆盖。"""
        ct = CostTracker(model_name="gpt-4o")
        ct.record(prompt_tokens=1000, cost=0.123)
        assert ct._records[0].cost_usd == 0.123

    def test_record_zero_cost_when_no_tokens(self):
        """prompt_tokens=0 且 cost=0 时 cost_usd=0。"""
        ct = CostTracker()
        ct.record(model="gpt-4o", prompt_tokens=0, cost=0)
        assert ct._records[0].cost_usd == 0.0

    def test_record_backward_compat_tokens(self):
        """旧签名 tokens 参数映射到 prompt_tokens。"""
        ct = CostTracker()
        ct.record(tokens=200, model_name="qwen")
        assert ct._records[0].prompt_tokens == 200
        assert ct._records[0].model == "qwen"

    def test_record_backward_compat_model_name(self):
        """旧签名 model_name 参数映射到 model。"""
        ct = CostTracker()
        ct.record(model_name="claude", tokens=50)
        assert ct._records[0].model == "claude"

    def test_record_new_params_take_precedence(self):
        """新签名参数优先于旧签名。"""
        ct = CostTracker()
        ct.record(model="new_model", prompt_tokens=100,
                   tokens=999, model_name="old_model")
        assert ct._records[0].model == "new_model"
        assert ct._records[0].prompt_tokens == 100


# ─── CostTracker._estimate_cost ───


class TestCostTrackerEstimateCost:
    """CostTracker _estimate_cost 估算测试。"""

    def test_estimate_gpt4o(self):
        """gpt-4o 按单价表估算。"""
        ct = CostTracker(model_name="gpt-4o")
        cost = ct._estimate_cost(1000)
        # gpt-4o prompt price = 0.005/1K
        assert cost == pytest.approx(0.005, abs=0.001)

    def test_estimate_deepseek(self):
        """deepseek 按单价表估算。"""
        ct = CostTracker(model_name="deepseek")
        cost = ct._estimate_cost(1000)
        # deepseek prompt price = 0.0005/1K
        assert cost == pytest.approx(0.0005, abs=0.0001)

    def test_estimate_unknown_model(self):
        """未知模型按 base_cost_per_token + 0.01 估算。"""
        ct = CostTracker(model_name="unknown-model", base_cost_per_token=0.001)
        cost = ct._estimate_cost(100)
        assert cost == pytest.approx(100 * 0.001 + 0.01, abs=0.001)

    def test_estimate_with_explicit_model_name(self):
        """显式传入 model_name 参数。"""
        ct = CostTracker(model_name="default")
        cost = ct._estimate_cost(1000, model_name="qwen")
        # qwen prompt price = 0.001/1K
        assert cost == pytest.approx(0.001, abs=0.0001)


# ─── CostTracker.recent ───


class TestCostTrackerRecent:
    """CostTracker recent 方法测试。"""

    def test_recent_returns_last_n(self):
        """返回最后 n 条记录。"""
        ct = CostTracker()
        for i in range(10):
            ct.record(model="m", prompt_tokens=i * 10)
        recent = ct.recent(3)
        assert len(recent) == 3
        assert recent[0].prompt_tokens == 70
        assert recent[2].prompt_tokens == 90

    def test_recent_returns_all_when_fewer_than_n(self):
        """记录少于 n 时返回全部。"""
        ct = CostTracker()
        ct.record(model="m", prompt_tokens=10)
        ct.record(model="m", prompt_tokens=20)
        recent = ct.recent(10)
        assert len(recent) == 2

    def test_recent_empty_records(self):
        """无记录时返回空列表。"""
        ct = CostTracker()
        assert ct.recent(5) == []


# ─── CostTracker.summary ───


class TestCostTrackerSummary:
    """CostTracker summary 方法测试。"""

    def test_summary_empty(self):
        """无记录时返回零值摘要。"""
        ct = CostTracker(model_name="gpt-4o")
        s = ct.summary()
        assert s["total_estimated"] == 0.0
        assert s["total_actual"] == 0.0
        assert s["avg_tokens_per_call"] == 0.0
        assert s["total_calls"] == 0

    def test_summary_with_records(self):
        """有记录时汇总正确。"""
        ct = CostTracker(model_name="gpt-4o")
        ct.record(model="gpt-4o", prompt_tokens=100, cost=0.01, source="rsi")
        ct.record(model="gpt-4o", prompt_tokens=200, cost=0.02, source="chat")
        s = ct.summary()
        assert s["total_calls"] == 2
        assert s["total_actual"] == pytest.approx(0.03, abs=0.001)
        assert s["total_prompt_tokens"] == 300
        assert s["avg_tokens_per_call"] == 150.0
        assert s["model_name"] == "gpt-4o"

    def test_summary_total_estimated(self):
        """total_estimated 基于单价表计算。"""
        ct = CostTracker(model_name="gpt-4o")
        ct.record(model="gpt-4o", prompt_tokens=1000, cost=0.01)
        s = ct.summary()
        # estimated uses _estimate_cost, actual uses cost_usd
        assert s["total_estimated"] > 0
        assert s["total_actual"] == 0.01