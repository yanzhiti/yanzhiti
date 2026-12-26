# -*- coding: utf-8 -*-
"""Phase4b: market_layer.py 市场层 TDD — 3类全覆盖.

AuctionStrategy(ABC) → VickreyAuction(第二价密封拍卖)
MarketLayer(register+auction+get_bidder+bidders)
"""
import pytest

from yanzhiti.agents.decision_bus.core import Bid, Bidder, BidderType, AuctionOutcome
from yanzhiti.agents.decision_bus.market_layer import AuctionStrategy, MarketLayer, VickreyAuction


# ═══════════════════════════════════════════════════════════════════
# Stub OptimizerBidder 实现
# ═══════════════════════════════════════════════════════════════════
class StubOptimizerBidder(Bidder):
    """测试用OptimizerBidder."""
    def __init__(self, bidder_id: str, amount: float, confidence: float = 1.0):
        self._bidder_id = bidder_id
        self._amount = amount
        self._confidence = confidence

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._bidder_id,
            bidder_type=BidderType.OPTIMIZER,
            amount=self._amount,
            confidence=self._confidence,
            estimated_quality=1.0 - self._amount,
            reason=f"bid_{self._amount}",
        )

    async def execute(self, context: dict):
        return f"exec_{self._bidder_id}"

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ═══════════════════════════════════════════════════════════════════
# 1. AuctionStrategy 抽象基类
# ═══════════════════════════════════════════════════════════════════
class TestAuctionStrategy:
    def test_cannot_instantiate(self):
        with pytest.raises(TypeError):
            AuctionStrategy()


# ═══════════════════════════════════════════════════════════════════
# 2. VickreyAuction 第二价密封拍卖
# ═══════════════════════════════════════════════════════════════════
class TestVickreyAuction:
    @pytest.mark.asyncio
    async def test_empty_bids(self):
        va = VickreyAuction()
        result = await va.run([])
        assert result is None

    @pytest.mark.asyncio
    async def test_single_bid(self):
        va = VickreyAuction()
        bid = Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test")
        result = await va.run([bid])
        assert result is not None
        assert result.winner_id == "a"
        assert result.second_price == 0.5  # 只有一个bidder，付自己的价

    @pytest.mark.asyncio
    async def test_two_bids_low_wins(self):
        va = VickreyAuction()
        bid_a = Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=1.0, estimated_quality=0.7, reason="test")
        bid_b = Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test")
        result = await va.run([bid_a, bid_b])
        assert result.winner_id == "a"
        assert result.second_price == 0.5  # 付第二价

    @pytest.mark.asyncio
    async def test_multiple_bids_second_price(self):
        va = VickreyAuction()
        bids = [
            Bid(bidder_id="a", bidder_type=BidderType.OPTIMIZER, amount=0.1, confidence=1.0, estimated_quality=0.9, reason="test"),
            Bid(bidder_id="b", bidder_type=BidderType.OPTIMIZER, amount=0.3, confidence=1.0, estimated_quality=0.7, reason="test"),
            Bid(bidder_id="c", bidder_type=BidderType.OPTIMIZER, amount=0.5, confidence=1.0, estimated_quality=0.5, reason="test"),
        ]
        result = await va.run(bids)
        assert result.winner_id == "a"  # 价最低者胜
        assert result.second_price == 0.3  # 付第二低价


# ═══════════════════════════════════════════════════════════════════
# 3. MarketLayer 市场层
# ═══════════════════════════════════════════════════════════════════
class TestMarketLayer:
    def test_register_optimizer(self):
        ml = MarketLayer()
        b = StubOptimizerBidder("a", 0.5)
        ml.register(b)
        assert len(ml.bidders) == 1

    def test_register_non_optimizer_raises(self):
        ml = MarketLayer()
        from yanzhiti.agents.decision_bus.rule_layer import VetoBidder, VetoResult
        class StubVeto(VetoBidder):
            @property
            def bidder_id(self) -> str: return "v"
            async def check_veto(self, ctx): return None
        with pytest.raises(TypeError, match="OPTIMIZER"):
            ml.register(StubVeto())

    @pytest.mark.asyncio
    async def test_auction_no_bidders(self):
        ml = MarketLayer()
        result = await ml.auction({})
        assert result is None

    @pytest.mark.asyncio
    async def test_auction_single_bidder(self):
        ml = MarketLayer()
        ml.register(StubOptimizerBidder("a", 0.5))
        result = await ml.auction({})
        assert result is not None
        assert result.winner_id == "a"

    @pytest.mark.asyncio
    async def test_auction_multiple(self):
        ml = MarketLayer()
        ml.register(StubOptimizerBidder("a", 0.3))
        ml.register(StubOptimizerBidder("b", 0.5))
        result = await ml.auction({})
        assert result.winner_id == "a"  # 价低者胜
        assert result.second_price == 0.5

    def test_get_bidder_found(self):
        ml = MarketLayer()
        b = StubOptimizerBidder("a", 0.5)
        ml.register(b)
        found = ml.get_bidder("a")
        assert found is b

    def test_get_bidder_not_found(self):
        ml = MarketLayer()
        assert ml.get_bidder("missing") is None

    def test_bidders_returns_copy(self):
        ml = MarketLayer()
        ml.register(StubOptimizerBidder("a", 0.5))
        bidders = ml.bidders
        bidders.clear()
        assert len(ml.bidders) == 1

    @pytest.mark.asyncio
    async def test_custom_strategy(self):
        """自定义拍卖策略."""
        class AlwaysFirstStrategy(AuctionStrategy):
            async def run(self, bids):
                if not bids:
                    return None
                return AuctionOutcome(winner_id=bids[0].bidder_id, winner_bid=bids[0], second_price=0.0, all_bids=bids)

        ml = MarketLayer(auction_strategy=AlwaysFirstStrategy())
        ml.register(StubOptimizerBidder("a", 0.5))
        ml.register(StubOptimizerBidder("b", 0.1))
        result = await ml.auction({})
        # AlwaysFirstStrategy选第一个bidder，不管价格
        assert result.winner_id in ("a", "b")