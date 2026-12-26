# -*- coding: utf-8 -*-
"""Phase3e 基础设施 TDD — EvalMetrics/EvalCollector/DecisionEvent/DecisionEventBus
+ CachedDecision/DecisionCache/EconomyCheckpoint (7类)."""
import asyncio
import json
import os
import tempfile
import time

import pytest

from yanzhiti.agents.decision_bus.eval import EvalMetrics, EvalCollector
from yanzhiti.agents.decision_bus.events import DecisionEvent, DecisionEventBus
from yanzhiti.agents.decision_bus.cache import CachedDecision, DecisionCache
from yanzhiti.agents.decision_bus.persistence import EconomyCheckpoint


# ── EvalMetrics ──────────────────────────────────────────────────
class TestEvalMetrics:
    """评估指标."""

    def test_default_values(self):
        m = EvalMetrics()
        assert m.policy_compliance_rate == 0.0
        assert m.safety_score == 0.0
        assert m.veto_false_positive_rate == 0.0
        assert m.auction_efficiency == 0.0
        assert m.cost_effectiveness == 0.0
        assert m.price_discovery_quality == 0.0
        assert m.success_rate == 0.0
        assert m.token_efficiency == 0.0
        assert m.evolution_gain == 0.0
        assert m.pseudo_evolution_score == 0.0
        assert m.pass_k == 0.0
        assert m.backward_transfer == 0.0

    def test_custom_values(self):
        m = EvalMetrics(
            policy_compliance_rate=0.95, safety_score=0.9,
            auction_efficiency=0.8, success_rate=0.7,
            pass_k=0.85,
        )
        assert m.policy_compliance_rate == 0.95
        assert m.safety_score == 0.9
        assert m.auction_efficiency == 0.8

    def test_to_dict(self):
        m = EvalMetrics(policy_compliance_rate=0.9, auction_efficiency=0.8, success_rate=0.7)
        d = m.to_dict()
        assert "rule_layer" in d
        assert "market_layer" in d
        assert "evolution_layer" in d
        assert "global" in d
        assert d["rule_layer"]["policy_compliance_rate"] == 0.9
        assert d["market_layer"]["auction_efficiency"] == 0.8
        assert d["evolution_layer"]["success_rate"] == 0.7


# ── EvalCollector ────────────────────────────────────────────────
class TestEvalCollector:
    """评估指标收集器."""

    def test_empty_metrics(self):
        c = EvalCollector()
        m = c.compute_metrics()
        assert m.pass_k == 0.0

    def test_record_decision(self):
        c = EvalCollector()
        c.record_decision(True)
        c.record_decision(True)
        c.record_decision(False)
        stats = c.get_stats()
        assert stats["total_decisions"] == 3

    def test_record_veto(self):
        c = EvalCollector()
        c.record_veto(True, "safety", was_correct=True)
        c.record_veto(True, "cost", was_correct=False)
        c.record_veto(False, "")
        m = c.compute_metrics()
        # 2 triggered, 1 correct, 1 false positive
        assert m.veto_false_positive_rate == pytest.approx(0.5)
        assert m.safety_score == pytest.approx(0.5)

    def test_record_auction(self):
        c = EvalCollector()
        # 模拟拍卖结果对象
        class MockOutcome:
            winner_id = "w1"
            second_price = 0.5
            all_bids = [1, 2, 3]
        c.record_auction(MockOutcome())
        m = c.compute_metrics()
        assert m.auction_efficiency > 0

    def test_record_evolution(self):
        c = EvalCollector()
        c.record_evolution(True, token_count=1000, fitness_before=0.5, fitness_after=0.7)
        c.record_evolution(False, token_count=500, fitness_before=0.6, fitness_after=0.5)
        m = c.compute_metrics()
        assert m.success_rate == pytest.approx(0.5)
        assert m.evolution_gain == pytest.approx(0.05)  # (0.2 + (-0.1)) / 2

    def test_pass_k_all_pass(self):
        c = EvalCollector(k=3)
        for _ in range(10):
            c.record_decision(True)
        m = c.compute_metrics()
        assert m.pass_k == 1.0

    def test_pass_k_mixed(self):
        c = EvalCollector(k=2)
        for _ in range(5):
            c.record_decision(True)
        for _ in range(5):
            c.record_decision(False)
        m = c.compute_metrics()
        # pass@2 should be between 0 and 1
        assert 0.0 <= m.pass_k <= 1.0

    def test_metrics_cache(self):
        c = EvalCollector()
        c.record_decision(True)
        m1 = c.compute_metrics()
        m2 = c.compute_metrics()  # should hit cache
        assert m1 is m2  # same object from cache

    def test_get_stats(self):
        c = EvalCollector()
        c.record_decision(True)
        c.record_veto(True)
        c.record_auction(type("O", (), {"winner_id": "", "second_price": 0, "all_bids": []})())
        c.record_evolution(True)
        stats = c.get_stats()
        assert stats["total_decisions"] == 1
        assert stats["total_vetoes"] == 1
        assert stats["total_auctions"] == 1
        assert stats["total_evolutions"] == 1


# ── DecisionEvent ────────────────────────────────────────────────
class TestDecisionEvent:
    """决策事件."""

    def test_default_values(self):
        e = DecisionEvent(event_type="veto_triggered")
        assert e.event_type == "veto_triggered"
        assert e.timestamp > 0
        assert e.data is None
        assert e.source == ""

    def test_custom_values(self):
        e = DecisionEvent(event_type="auction_won", timestamp=0.0, data={"price": 0.5}, source="MarketLayer")
        assert e.timestamp == 0.0
        assert e.data == {"price": 0.5}
        assert e.source == "MarketLayer"

    def test_to_dict(self):
        e = DecisionEvent(event_type="test", data={"key": "val"}, source="src")
        d = e.to_dict()
        assert d["event_type"] == "test"
        assert d["source"] == "src"
        assert "timestamp" in d


# ── DecisionEventBus ─────────────────────────────────────────────
class TestDecisionEventBus:
    """决策事件总线."""

    def _run(self, coro):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    def test_emit_and_subscribe(self):
        bus = DecisionEventBus()
        queue = bus.subscribe()
        self._run(bus.emit("test_event", {"key": "val"}, "src"))
        event = queue.get_nowait()
        assert event.event_type == "test_event"
        assert event.source == "src"

    def test_unsubscribe(self):
        bus = DecisionEventBus()
        queue = bus.subscribe()
        bus.unsubscribe(queue)
        # After unsubscribe, queue should not receive events
        self._run(bus.emit("test", None, ""))
        assert queue.empty()

    def test_max_subscribers(self):
        bus = DecisionEventBus()
        for _ in range(bus.MAX_SUBSCRIBERS):
            bus.subscribe()
        with pytest.raises(RuntimeError, match="too many"):
            bus.subscribe()

    def test_snapshot(self):
        bus = DecisionEventBus()
        self._run(bus.emit("e1", None, "s1"))
        self._run(bus.emit("e2", None, "s2"))
        snap = bus.snapshot()
        assert snap["seq"] == 2
        assert len(snap["events"]) == 2
        assert snap["subscriber_count"] == 0

    def test_replay(self):
        bus = DecisionEventBus()
        events = [
            {"event_type": "r1", "timestamp": 1.0, "data": None, "source": "a"},
            {"event_type": "r2", "timestamp": 2.0, "data": None, "source": "b"},
        ]
        bus.replay(events)
        recent = bus.get_recent_events(limit=10)
        assert len(recent) == 2

    def test_query_by_type(self):
        bus = DecisionEventBus()
        self._run(bus.emit("veto", None, "RuleLayer"))
        self._run(bus.emit("auction", None, "MarketLayer"))
        self._run(bus.emit("veto", None, "RuleLayer"))
        results = bus.query(event_type="veto")
        assert len(results) == 2

    def test_query_by_source(self):
        bus = DecisionEventBus()
        self._run(bus.emit("veto", None, "RuleLayer"))
        self._run(bus.emit("auction", None, "MarketLayer"))
        results = bus.query(source="RuleLayer")
        assert len(results) == 1

    def test_get_recent_events(self):
        bus = DecisionEventBus()
        self._run(bus.emit("e1", None, ""))
        self._run(bus.emit("e2", None, ""))
        recent = bus.get_recent_events(limit=1)
        assert len(recent) == 1


# ── CachedDecision ───────────────────────────────────────────────
class TestCachedDecision:
    """缓存决策."""

    def test_default_values(self):
        c = CachedDecision(result="test", timestamp=0.0)
        assert c.result == "test"
        assert c.timestamp == 0.0
        assert c.cache_key == ""

    def test_is_expired(self):
        c = CachedDecision(result="old", timestamp=time.time() - 600)
        assert c.is_expired(ttl_seconds=300) is True

    def test_is_not_expired(self):
        c = CachedDecision(result="fresh", timestamp=time.time())
        assert c.is_expired(ttl_seconds=300) is False


# ── DecisionCache ────────────────────────────────────────────────
class TestDecisionCache:
    """决策缓存."""

    def _run(self, coro):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    def test_cache_miss_then_hit(self):
        cache = DecisionCache(ttl_seconds=300)
        call_count = 0

        async def auction_fn(ctx):
            nonlocal call_count
            call_count += 1
            return f"result_{call_count}"

        ctx = {"tool_name": "grep", "args": {"pattern": "test"}}
        r1 = self._run(cache.get_or_auction(ctx, auction_fn))
        assert r1 == "result_1"
        assert call_count == 1

        r2 = self._run(cache.get_or_auction(ctx, auction_fn))
        assert r2 == "result_1"  # 缓存命中
        assert call_count == 1  # 未再次调用

    def test_different_contexts(self):
        cache = DecisionCache()
        async def auction_fn(ctx):
            return ctx["tool_name"]

        r1 = self._run(cache.get_or_auction({"tool_name": "grep", "args": {}}, auction_fn))
        r2 = self._run(cache.get_or_auction({"tool_name": "ls", "args": {}}, auction_fn))
        assert r1 == "grep"
        assert r2 == "ls"

    def test_invalidate_all(self):
        cache = DecisionCache()
        async def auction_fn(ctx):
            return "result"

        self._run(cache.get_or_auction({"tool_name": "grep", "args": {}}, auction_fn))
        cache.invalidate()
        stats = cache.get_stats()
        assert stats["size"] == 0

    def test_invalidate_by_tool(self):
        cache = DecisionCache()
        async def auction_fn(ctx):
            return "result"

        self._run(cache.get_or_auction({"tool_name": "grep", "args": {}}, auction_fn))
        self._run(cache.get_or_auction({"tool_name": "ls", "args": {}}, auction_fn))
        cache.invalidate(tool_name="grep")
        stats = cache.get_stats()
        assert stats["size"] == 1  # only ls remains

    def test_get_stats(self):
        cache = DecisionCache()
        async def auction_fn(ctx):
            return "result"

        self._run(cache.get_or_auction({"tool_name": "t", "args": {}}, auction_fn))
        self._run(cache.get_or_auction({"tool_name": "t", "args": {}}, auction_fn))  # hit
        stats = cache.get_stats()
        assert stats["hits"] == 1
        assert stats["misses"] == 1
        assert stats["hit_rate"] == pytest.approx(0.5)


# ── EconomyCheckpoint ────────────────────────────────────────────
class TestEconomyCheckpoint:
    """经济状态检查点."""

    def test_init_creates_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp_dir = os.path.join(tmpdir, "checkpoints")
            cp = EconomyCheckpoint(checkpoint_dir=cp_dir)
            assert os.path.isdir(cp_dir)

    def test_should_checkpoint(self):
        cp = EconomyCheckpoint(checkpoint_interval=3)
        assert cp.should_checkpoint() is False  # 1
        assert cp.should_checkpoint() is False  # 2
        assert cp.should_checkpoint() is True   # 3

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir, checkpoint_interval=1)
            state = {"balances": {"a1": 100.0}, "treasury": 50.0}
            cp.save(state)
            loaded = cp.load()
            assert loaded is not None
            assert loaded["balances"]["a1"] == 100.0
            assert loaded["treasury"] == 50.0
            assert "saved_at" in loaded

    def test_load_nonexistent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir)
            result = cp.load()
            assert result is None

    def test_checkpoint_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir)
            assert cp.checkpoint_path.name == "economy_state.json"

    def test_transaction_count_persistence(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cp = EconomyCheckpoint(checkpoint_dir=tmpdir, checkpoint_interval=1)
            cp.should_checkpoint()  # count=1
            cp.save({"test": True})
            # Load restores transaction_count
            loaded = cp.load()
            assert loaded["transaction_count"] == 1