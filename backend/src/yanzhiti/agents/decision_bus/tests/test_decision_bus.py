"""DecisionBus 冒烟测试 - 零依赖"""
import asyncio

from yanzhiti.agents.decision_bus import (
    DecisionBus,
    DecisionBusBuilder,
    Bid,
    BidderType,
    RuleLayer,
    MarketLayer,
    VickreyAuction,
    WorldModelLayer,
    MCTSPlanner,
    AuctionOutcome,
)
from yanzhiti.agents.decision_bus.rule_layer import VetoBidder


class PassVeto(VetoBidder):
    """永远放行的具体 VetoBidder 实现"""
    def __init__(self, bidder_id: str):
        self._id = bidder_id

    @property
    def bidder_id(self) -> str:
        return self._id

    async def check_veto(self, context: dict):
        # 返回 None 表示放行
        return None


def test_builder_and_register():
    bus = (
        DecisionBusBuilder()
        .add_bidder(PassVeto("v1"))
        .without_world_model()
        .build()
    )
    assert isinstance(bus, DecisionBus)
    assert bus.get_stats() is not None


def test_decide_runs():
    bus = (
        DecisionBusBuilder()
        .add_bidder(PassVeto("v1"))
        .without_world_model()
        .without_eval()
        .build()
    )
    result = asyncio.run(bus.decide({"task": "do something"}))
    assert result is not None


def test_rule_layer_and_market_layer():
    rl = RuleLayer()
    rl.register(PassVeto("r1"))
    assert any(b.bidder_id == "r1" for b in rl.bidders)

    ml = MarketLayer()
    assert ml.get_bidder is not None


def test_vickrey_auction_and_world_model():
    auction = VickreyAuction()
    assert auction is not None
    # 构造两个 bid 运行一次拍卖
    b1 = Bid("x", BidderType.VETO, 1.0, confidence=0.9)
    b2 = Bid("y", BidderType.VETO, 0.5, confidence=0.6)
    outcome = asyncio.run(auction.run([b1, b2]))
    assert isinstance(outcome, AuctionOutcome)

    planner = MCTSPlanner()
    wm = WorldModelLayer(planner=planner, enable_mcts=False)
    assert wm is not None
