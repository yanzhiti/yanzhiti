# -*- coding: utf-8 -*-
"""Phase4c: market_layer_vcg + settlement + shapley TDD — 3模块全覆盖.

IterativeVCGStrategy(迭代VCG拍卖) → SettlementRecord/SettlementProvider/InMemorySettlement(结算)
→ ShapleyAttributor(Shapley归因)
"""
import pytest

from yanzhiti.agents.decision_bus.core import Bid, BidderType, AuctionOutcome
from yanzhiti.agents.decision_bus.market_layer_vcg import IterativeVCGStrategy
from yanzhiti.agents.decision_bus.settlement import (
    InMemorySettlement,
    SettlementProvider,
    SettlementRecord,
)
from yanzhiti.agents.decision_bus.shapley import ShapleyAttributor


# ═══════════════════════════════════════════════════════════════════
# 1. IterativeVCGStrategy
# ═══════════════════════════════════════════════════════════════════
class TestIterativeVCGStrategy:
    @pytest.mark.asyncio
    async def test_empty_bids(self):
        vcg = IterativeVCGStrategy()
        result = await vcg.run([])
        assert result is None

    @pytest.mark.asyncio
    async def test_single_bid(self):
        vcg = IterativeVCGStrategy()
        bid = Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test")
        result = await vcg.run([bid])
        assert result.winner_id == "a"
        assert result.second_price == 0.5

    @pytest.mark.asyncio
    async def test_two_bids_vickrey(self):
        """2个bid→直接Vickrey结果(不进入VCG迭代)."""
        vcg = IterativeVCGStrategy()
        bids = [
            Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=1.0, estimated_quality=0.7, reason="test"),
            Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test"),
        ]
        result = await vcg.run(bids)
        assert result.winner_id == "a"
        assert result.second_price == 0.5

    @pytest.mark.asyncio
    async def test_three_bids_vcg_price(self):
        """3+个bid→VCG价格(当前简化实现=第二价)."""
        vcg = IterativeVCGStrategy()
        bids = [
            Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=1.0, estimated_quality=0.9, reason="test"),
            Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=1.0, estimated_quality=0.7, reason="test"),
            Bid(bidder_id="c", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test"),
        ]
        result = await vcg.run(bids)
        assert result.winner_id == "a"
        # VCG价格=第二价(简化实现)
        assert result.second_price == 0.3

    @pytest.mark.asyncio
    async def test_max_rounds_1(self):
        """max_rounds=1→直接Vickrey结果."""
        vcg = IterativeVCGStrategy(max_rounds=1)
        bids = [
            Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=1.0, estimated_quality=0.9, reason="test"),
            Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=1.0, estimated_quality=0.7, reason="test"),
            Bid(bidder_id="c", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test"),
        ]
        result = await vcg.run(bids)
        assert result.winner_id == "a"
        assert result.second_price == 0.3  # Vickrey第二价


# ═══════════════════════════════════════════════════════════════════
# 2. SettlementRecord + SettlementProvider + InMemorySettlement
# ═══════════════════════════════════════════════════════════════════
class TestSettlementRecord:
    def test_defaults(self):
        r = SettlementRecord(payer_id="p1", payee_id="p2", amount=1.0)
        assert r.payer_id == "p1"
        assert r.payee_id == "p2"
        assert r.amount == 1.0
        assert r.currency == "USD"
        assert r.transaction_id == ""
        assert r.status == "pending"
        assert r.metadata == {}

    def test_custom(self):
        r = SettlementRecord(payer_id="p1", payee_id="p2", amount=5.0, currency="EUR", transaction_id="tx_001", status="settled")
        assert r.currency == "EUR"
        assert r.transaction_id == "tx_001"
        assert r.status == "settled"


class TestSettlementProvider:
    def test_cannot_instantiate(self):
        with pytest.raises(TypeError):
            SettlementProvider()


class TestInMemorySettlement:
    @pytest.mark.asyncio
    async def test_initial_balance(self):
        ims = InMemorySettlement(initial_balance=200.0)
        assert ims.get_balance("agent_a") == 200.0

    @pytest.mark.asyncio
    async def test_settle_success(self):
        ims = InMemorySettlement(initial_balance=100.0)
        record = SettlementRecord(payer_id="a", payee_id="b", amount=10.0)
        result = await ims.settle(record)
        assert result.status == "settled"
        assert result.transaction_id.startswith("tx_")
        assert ims.get_balance("a") == 90.0
        assert ims.get_balance("b") == 110.0

    @pytest.mark.asyncio
    async def test_settle_insufficient_balance(self):
        ims = InMemorySettlement(initial_balance=5.0)
        record = SettlementRecord(payer_id="a", payee_id="b", amount=10.0)
        result = await ims.settle(record)
        assert result.status == "failed"
        assert "failure_reason" in result.metadata

    @pytest.mark.asyncio
    async def test_verify_found(self):
        ims = InMemorySettlement(initial_balance=100.0)
        record = SettlementRecord(payer_id="a", payee_id="b", amount=10.0)
        result = await ims.settle(record)
        verified = await ims.verify(result.transaction_id)
        assert verified is not None
        assert verified.transaction_id == result.transaction_id

    @pytest.mark.asyncio
    async def test_verify_not_found(self):
        ims = InMemorySettlement()
        result = await ims.verify("nonexistent")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_stats(self):
        ims = InMemorySettlement(initial_balance=100.0)
        await ims.settle(SettlementRecord(payer_id="a", payee_id="b", amount=10.0))
        await ims.settle(SettlementRecord(payer_id="a", payee_id="b", amount=5.0))
        stats = ims.get_stats()
        assert stats["total_transactions"] == 2
        assert stats["settled"] == 2
        assert stats["failed"] == 0
        assert stats["total_volume"] == 15.0


# ═══════════════════════════════════════════════════════════════════
# 3. ShapleyAttributor
# ═══════════════════════════════════════════════════════════════════
class TestShapleyAttributor:
    def test_empty(self):
        sa = ShapleyAttributor()
        result = sa.attribute([], lambda ids: 0)
        assert result == {}

    def test_single_bidder(self):
        sa = ShapleyAttributor()
        result = sa.attribute(["a"], lambda ids: 10.0)
        assert result == {"a": 10.0}

    def test_two_equal_contributors(self):
        """两个等贡献者→Shapley值相等."""
        sa = ShapleyAttributor()
        # 联盟价值: 空集=0, {a}=5, {b}=5, {a,b}=10
        def value_fn(ids):
            s = set(ids)
            if not s: return 0.0
            if s == {"a"}: return 5.0
            if s == {"b"}: return 5.0
            if s == {"a", "b"}: return 10.0
            return 0.0
        result = sa.attribute(["a", "b"], value_fn)
        assert abs(result["a"] - 5.0) < 0.01
        assert abs(result["b"] - 5.0) < 0.01

    def test_three_exact(self):
        """3个bidder→精确计算(≤5)."""
        sa = ShapleyAttributor()
        # 联盟价值: 单人=1, 双人=3, 三人=6
        def value_fn(ids):
            n = len(ids)
            if n == 0: return 0.0
            if n == 1: return 1.0
            if n == 2: return 3.0
            return 6.0
        result = sa.attribute(["a", "b", "c"], value_fn)
        # 对称贡献者→Shapley值相等=6/3=2
        for v in result.values():
            assert abs(v - 2.0) < 0.01

    def test_large_monte_carlo(self):
        """6个bidder→蒙特卡洛采样(>5)."""
        sa = ShapleyAttributor(sample_count=500)
        # 联盟价值=len(ids)
        def value_fn(ids):
            return float(len(ids))
        result = sa.attribute(["a", "b", "c", "d", "e", "f"], value_fn)
        # 对称贡献者→Shapley值≈1.0
        for v in result.values():
            assert abs(v - 1.0) < 0.2  # 蒙特卡洛有误差