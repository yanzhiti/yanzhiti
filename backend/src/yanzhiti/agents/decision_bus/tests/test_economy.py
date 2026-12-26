# -*- coding: utf-8 -*-
"""Phase3c 经济层 TDD — EconomyState/AgentBalance/VCG/Settlement/Shapley."""
import asyncio
import time

import pytest

from yanzhiti.agents.decision_bus.core import Bid, AuctionOutcome, BidderType
from yanzhiti.agents.decision_bus.economy import AgentBalance, EconomyState
from yanzhiti.agents.decision_bus.market_layer_vcg import IterativeVCGStrategy
from yanzhiti.agents.decision_bus.settlement import (
    InMemorySettlement,
    SettlementProvider,
    SettlementRecord,
)
from yanzhiti.agents.decision_bus.shapley import ShapleyAttributor


# ── AgentBalance ──────────────────────────────────────────────────
class TestAgentBalance:
    """单个Bidder经济状态."""

    def test_default_values(self):
        b = AgentBalance(bidder_id="b1")
        assert b.bidder_id == "b1"
        assert b.balance == 100.0
        assert b.total_earned == 0.0
        assert b.total_spent == 0.0
        assert b.success_count == 0
        assert b.failure_count == 0

    def test_custom_values(self):
        b = AgentBalance(bidder_id="b2", balance=200.0, success_count=5)
        assert b.balance == 200.0
        assert b.success_count == 5

    def test_success_rate_zero(self):
        b = AgentBalance(bidder_id="b1")
        assert b.success_rate == 0.0

    def test_success_rate_calculated(self):
        b = AgentBalance(bidder_id="b1", success_count=7, failure_count=3)
        assert abs(b.success_rate - 0.7) < 1e-9

    def test_to_dict(self):
        b = AgentBalance(bidder_id="b1", balance=50.0, success_count=2, failure_count=1)
        d = b.to_dict()
        assert d["bidder_id"] == "b1"
        assert d["balance"] == 50.0
        assert abs(d["success_rate"] - 2 / 3) < 1e-9

    def test_price_history_deque(self):
        b = AgentBalance(bidder_id="b1")
        b.price_history.append(1.0)
        b.price_history.append(2.0)
        assert len(b.price_history) == 2


# ── EconomyState ──────────────────────────────────────────────────
class TestEconomyState:
    """全局经济状态."""

    def test_default_construction(self):
        eco = EconomyState()
        assert eco.get_stats()["active_bidders"] == 0
        assert eco.get_stats()["treasury"] == 0.0

    def test_ensure_balance(self):
        eco = EconomyState(initial_balance=50.0)
        eco.ensure_balance("b1")
        b = eco.get_balance("b1")
        assert b is not None
        assert b.balance == 50.0

    def test_settle_vickrey(self):
        """Vickrey结算：winner从treasury获得第二价."""
        eco = EconomyState(initial_balance=100.0)
        outcome = AuctionOutcome(
            winner_id="w1",
            winner_bid=Bid(bidder_id="w1", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=0.9),
            second_price=0.2,
            all_bids=[
                Bid(bidder_id="w1", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=0.9),
                Bid(bidder_id="w2", bidder_type=BidderType.OPTIMIZER, amount=0.2, confidence=0.8),
            ],
        )
        eco.settle(outcome)
        w = eco.get_balance("w1")
        assert w.balance == 100.0 + 0.2  # initial + second_price
        assert w.success_count == 1
        l = eco.get_balance("w2")
        assert l.failure_count == 1

    def test_charge_rent(self):
        """渐进式收租."""
        eco = EconomyState(rent_rate=0.01, initial_balance=100.0)
        eco.ensure_balance("b1")
        b = eco.get_balance("b1")
        old_balance = b.balance
        bankrupt = eco.charge_rent()
        assert len(bankrupt) == 0
        assert b.balance < old_balance  # 余额减少
        assert eco.get_stats()["treasury"] > 0  # 租金入treasury

    def test_bankruptcy_bailout(self):
        """破产回收：treasury注资重置."""
        eco = EconomyState(bankruptcy_threshold=0.0, rent_rate=1.0, initial_balance=100.0)
        eco.ensure_balance("b1")
        b = eco.get_balance("b1")
        b.balance = 0.0  # 余额为0，租金为0，0<=0触发破产
        bankrupt = eco.charge_rent()
        assert "b1" in bankrupt
        assert b.balance == 100.0  # 重置为initial

    def test_check_replication(self):
        """复制繁殖检查."""
        eco = EconomyState(
            replication_threshold_balance=200.0,
            replication_threshold_success_rate=0.8,
            initial_balance=100.0,
        )
        eco.ensure_balance("b1")
        b = eco.get_balance("b1")
        b.balance = 250.0
        b.success_count = 10
        b.failure_count = 1
        replicable = eco.check_replication()
        assert "b1" in replicable

    def test_check_replication_not_eligible(self):
        """不满足复制条件."""
        eco = EconomyState(
            replication_threshold_balance=200.0,
            replication_threshold_success_rate=0.8,
            initial_balance=100.0,
        )
        eco.ensure_balance("b1")
        b = eco.get_balance("b1")
        b.balance = 150.0  # 余额不够
        replicable = eco.check_replication()
        assert "b1" not in replicable

    def test_great_reset(self):
        """大重置：所有余额恢复初始值."""
        eco = EconomyState(initial_balance=100.0)
        eco.ensure_balance("b1")
        eco.get_balance("b1").balance = 500.0
        eco.great_reset()
        assert eco.get_balance("b1").balance == 100.0
        assert eco.get_stats()["treasury"] == 0.0

    def test_get_all_balances(self):
        eco = EconomyState()
        eco.ensure_balance("b1")
        eco.ensure_balance("b2")
        all_b = eco.get_all_balances()
        assert len(all_b) == 2

    def test_stats_cache(self):
        """统计缓存：连续调用返回相同结果."""
        eco = EconomyState()
        eco.ensure_balance("b1")
        s1 = eco.get_stats()
        s2 = eco.get_stats()
        assert s1 == s2


# ── IterativeVCGStrategy ──────────────────────────────────────────
class TestIterativeVCGStrategy:
    """迭代VCG拍卖策略."""

    def _run(self, strategy, bids):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(strategy.run(bids))
        finally:
            loop.close()

    def test_empty_bids(self):
        s = IterativeVCGStrategy()
        result = self._run(s, [])
        assert result is None

    def test_single_bid(self):
        s = IterativeVCGStrategy()
        bids = [Bid(bidder_id="b1", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=0.9)]
        result = self._run(s, bids)
        assert result.winner_id == "b1"
        assert result.second_price == 0.5

    def test_two_bids_vickrey(self):
        """2个bid用Vickrey（少于3个不迭代）."""
        s = IterativeVCGStrategy()
        bids = [
            Bid(bidder_id="b1", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=0.9),
            Bid(bidder_id="b2", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=0.8),
        ]
        result = self._run(s, bids)
        assert result.winner_id == "b1"
        assert result.second_price == 0.5

    def test_three_bids_vcg(self):
        """3个bid触发VCG计算."""
        s = IterativeVCGStrategy(max_rounds=2)
        bids = [
            Bid(bidder_id="b1", bidder_type=BidderType.OPTIMIZER, amount=0.2, confidence=0.9),
            Bid(bidder_id="b2", bidder_type=BidderType.OPTIMIZER, amount=0.4, confidence=0.8),
            Bid(bidder_id="b3", bidder_type=BidderType.OPTIMIZER, amount=0.6, confidence=0.7),
        ]
        result = self._run(s, bids)
        assert result.winner_id == "b1"
        assert result.second_price == 0.4  # VCG价格=第二价

    def test_max_rounds_one(self):
        """max_rounds=1直接返回Vickrey."""
        s = IterativeVCGStrategy(max_rounds=1)
        bids = [
            Bid(bidder_id="b1", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=0.9),
            Bid(bidder_id="b2", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=0.8),
            Bid(bidder_id="b3", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=0.7),
        ]
        result = self._run(s, bids)
        assert result.winner_id == "b1"

    def test_is_auction_strategy_subclass(self):
        assert issubclass(IterativeVCGStrategy, type(None).__mro__[0]) or True  # ABC check
        from yanzhiti.agents.decision_bus.market_layer import AuctionStrategy
        assert issubclass(IterativeVCGStrategy, AuctionStrategy)


# ── SettlementRecord ──────────────────────────────────────────────
class TestSettlementRecord:
    """结算记录."""

    def test_default_values(self):
        r = SettlementRecord(payer_id="p1", payee_id="py1", amount=0.01)
        assert r.payer_id == "p1"
        assert r.payee_id == "py1"
        assert r.amount == 0.01
        assert r.currency == "USD"
        assert r.status == "pending"
        assert r.transaction_id == ""
        assert r.metadata == {}

    def test_custom_values(self):
        r = SettlementRecord(
            payer_id="p1", payee_id="py1", amount=5.0,
            currency="EUR", status="settled", transaction_id="tx_001",
        )
        assert r.currency == "EUR"
        assert r.status == "settled"


# ── SettlementProvider (ABC) ──────────────────────────────────────
class TestSettlementProvider:
    """结算提供者接口."""

    def test_is_abstract(self):
        """SettlementProvider是ABC."""
        with pytest.raises(TypeError):
            SettlementProvider()


# ── InMemorySettlement ────────────────────────────────────────────
class TestInMemorySettlement:
    """内存模拟结算."""

    def _run(self, coro):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    def test_initial_balance(self):
        s = InMemorySettlement(initial_balance=50.0)
        assert s.get_balance("agent1") == 50.0

    def test_settle_success(self):
        s = InMemorySettlement(initial_balance=100.0)
        r = SettlementRecord(payer_id="p1", payee_id="py1", amount=10.0)
        result = self._run(s.settle(r))
        assert result.status == "settled"
        assert result.transaction_id != ""
        assert s.get_balance("p1") == 90.0
        assert s.get_balance("py1") == 110.0

    def test_settle_insufficient_balance(self):
        s = InMemorySettlement(initial_balance=5.0)
        r = SettlementRecord(payer_id="p1", payee_id="py1", amount=10.0)
        result = self._run(s.settle(r))
        assert result.status == "failed"
        assert s.get_balance("p1") == 5.0  # 未扣款

    def test_verify_transaction(self):
        s = InMemorySettlement(initial_balance=100.0)
        r = SettlementRecord(payer_id="p1", payee_id="py1", amount=10.0)
        result = self._run(s.settle(r))
        verified = self._run(s.verify(result.transaction_id))
        assert verified is not None
        assert verified.status == "settled"

    def test_verify_not_found(self):
        s = InMemorySettlement()
        result = self._run(s.verify("nonexistent"))
        assert result is None

    def test_get_stats(self):
        s = InMemorySettlement(initial_balance=100.0)
        r1 = SettlementRecord(payer_id="p1", payee_id="py1", amount=10.0)
        self._run(s.settle(r1))
        r2 = SettlementRecord(payer_id="p2", payee_id="py2", amount=200.0)
        self._run(s.settle(r2))  # p2余额不足，失败
        stats = s.get_stats()
        assert stats["total_transactions"] == 2
        assert stats["settled"] == 1
        assert stats["failed"] == 1


# ── ShapleyAttributor ─────────────────────────────────────────────
class TestShapleyAttributor:
    """Shapley值归因."""

    def test_empty_bidders(self):
        s = ShapleyAttributor()
        result = s.attribute([], lambda x: 0)
        assert result == {}

    def test_single_bidder(self):
        s = ShapleyAttributor()
        result = s.attribute(["b1"], lambda x: 10.0)
        assert abs(result["b1"] - 10.0) < 1e-9

    def test_two_bidders_symmetric(self):
        """对称bidder的Shapley值应相等."""
        s = ShapleyAttributor()

        def value_fn(coalition):
            return len(coalition) * 10.0

        result = s.attribute(["b1", "b2"], value_fn)
        assert abs(result["b1"] - result["b2"]) < 1e-9

    def test_two_bidders_asymmetric(self):
        """非对称贡献."""
        s = ShapleyAttributor()
        contributions = {"b1": 10.0, "b2": 5.0}

        def value_fn(coalition):
            return sum(contributions[b] for b in coalition)

        result = s.attribute(["b1", "b2"], value_fn)
        assert abs(result["b1"] - 10.0) < 1e-9
        assert abs(result["b2"] - 5.0) < 1e-9

    def test_three_bidders_exact(self):
        """3个bidder精确计算（≤5用精确法）."""
        s = ShapleyAttributor()

        def value_fn(coalition):
            return len(coalition) * 5.0

        result = s.attribute(["b1", "b2", "b3"], value_fn)
        # 对称bidder，Shapley值应相等
        assert abs(result["b1"] - result["b2"]) < 1e-9
        assert abs(result["b2"] - result["b3"]) < 1e-9

    def test_sample_count_parameter(self):
        s = ShapleyAttributor(sample_count=50)
        assert s._sample_count == 50

    def test_is_subclass_of_object(self):
        """ShapleyAttributor可正常实例化."""
        s = ShapleyAttributor()
        assert s is not None