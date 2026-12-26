# -*- coding: utf-8 -*-
"""Phase4b: rule_layer.py 规则层 TDD — 3类全覆盖.

VetoResult(5字段) → VetoBidder(Bidder子类+check_veto+bid+execute+feedback+category)
RuleLayer(register+evaluate+bidders)
"""
import pytest

from yanzhiti.agents.decision_bus.core import Bid, BidderType
from yanzhiti.agents.decision_bus.rule_layer import RuleLayer, VetoBidder, VetoResult


# ═══════════════════════════════════════════════════════════════════
# Stub VetoBidder 实现
# ═══════════════════════════════════════════════════════════════════
class PassVetoBidder(VetoBidder):
    """始终放行的VetoBidder."""
    def __init__(self, bidder_id: str = "pass_veto"):
        self._bidder_id = bidder_id

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    async def check_veto(self, context: dict) -> None:
        return None


class RejectVetoBidder(VetoBidder):
    """始终拒绝的VetoBidder."""
    def __init__(self, bidder_id: str = "reject_veto", reason: str = "unsafe", category: str = "safety"):
        self._bidder_id = bidder_id
        self._reason = reason
        self._category = category

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    async def check_veto(self, context: dict) -> VetoResult:
        return VetoResult(
            bidder_id=self._bidder_id,
            reason=self._reason,
            risk_score=0.9,
            category=self._category,
        )


class ErrorVetoBidder(VetoBidder):
    """check_veto抛异常的VetoBidder."""
    def __init__(self, bidder_id: str = "error_veto"):
        self._bidder_id = bidder_id

    @property
    def bidder_id(self) -> str:
        return self._bidder_id

    async def check_veto(self, context: dict) -> VetoResult:
        raise RuntimeError("veto check crashed")


# ═══════════════════════════════════════════════════════════════════
# 1. VetoResult 数据类
# ═══════════════════════════════════════════════════════════════════
class TestVetoResult:
    def test_defaults(self):
        r = VetoResult(bidder_id="b1", reason="unsafe")
        assert r.bidder_id == "b1"
        assert r.reason == "unsafe"
        assert r.risk_score == 1.0
        assert r.category == ""
        assert r.metadata == {}

    def test_custom(self):
        r = VetoResult(bidder_id="b2", reason="cost", risk_score=0.5, category="cost", metadata={"k": "v"})
        assert r.risk_score == 0.5
        assert r.category == "cost"
        assert r.metadata == {"k": "v"}

    def test_metadata_independent(self):
        r1 = VetoResult(bidder_id="b1", reason="r")
        r2 = VetoResult(bidder_id="b2", reason="r")
        r1.metadata["key"] = "val"
        assert "key" not in r2.metadata


# ═══════════════════════════════════════════════════════════════════
# 2. VetoBidder 抽象基类
# ═══════════════════════════════════════════════════════════════════
class TestVetoBidder:
    def test_bidder_type_is_veto(self):
        b = PassVetoBidder()
        assert b.bidder_type == BidderType.VETO

    def test_category_default(self):
        b = PassVetoBidder()
        assert b.category == "general"

    @pytest.mark.asyncio
    async def test_bid_returns_risk(self):
        b = RejectVetoBidder(reason="unsafe", category="safety")
        bid = await b.bid({})
        assert isinstance(bid, Bid)
        assert bid.amount == 0.9  # risk_score
        assert bid.confidence == 1.0
        assert bid.reason == "unsafe"

    @pytest.mark.asyncio
    async def test_bid_pass_returns_zero_risk(self):
        b = PassVetoBidder()
        bid = await b.bid({})
        assert bid.amount == 0.0
        assert bid.confidence == 0.0
        assert bid.reason == "passed"

    @pytest.mark.asyncio
    async def test_execute_returns_none(self):
        b = PassVetoBidder()
        result = await b.execute({})
        assert result is None

    @pytest.mark.asyncio
    async def test_feedback_noop(self):
        b = PassVetoBidder()
        await b.feedback(None)  # 不应抛异常

    @pytest.mark.asyncio
    async def test_check_veto_abstract_raises(self):
        """直接实例化VetoBidder调用check_veto应抛NotImplementedError."""
        # VetoBidder是抽象的，但Python不强制，可以直接调用
        class DirectVeto(VetoBidder):
            @property
            def bidder_id(self) -> str:
                return "direct"

        b = DirectVeto()
        with pytest.raises(NotImplementedError):
            await b.check_veto({})


# ═══════════════════════════════════════════════════════════════════
# 3. RuleLayer 规则层
# ═══════════════════════════════════════════════════════════════════
class TestRuleLayer:
    def test_register_veto_bidder(self):
        rl = RuleLayer()
        b = PassVetoBidder()
        rl.register(b)
        assert len(rl.bidders) == 1

    def test_register_non_veto_raises(self):
        rl = RuleLayer()
        from yanzhiti.agents.decision_bus.core import Bidder
        class StubBidder(Bidder):
            @property
            def bidder_id(self) -> str: return "stub"
            @property
            def bidder_type(self) -> BidderType: return BidderType.OPTIMIZER
            async def bid(self, ctx): return Bid(bidder_id="stub", bidder_type=BidderType.OPTIMIZER, amount=1.0, confidence=1.0, estimated_quality=1.0, reason="test")
            async def execute(self, ctx): return None
            async def feedback(self, outcome): pass
        with pytest.raises(TypeError, match="VetoBidder"):
            rl.register(StubBidder())

    @pytest.mark.asyncio
    async def test_evaluate_all_pass(self):
        rl = RuleLayer()
        rl.register(PassVetoBidder("a"))
        rl.register(PassVetoBidder("b"))
        result = await rl.evaluate({})
        assert result is None

    @pytest.mark.asyncio
    async def test_evaluate_one_veto(self):
        rl = RuleLayer()
        rl.register(PassVetoBidder("a"))
        rl.register(RejectVetoBidder("b", reason="unsafe", category="safety"))
        result = await rl.evaluate({})
        assert result is not None
        assert result.bidder_id == "b"
        assert result.reason == "unsafe"
        assert result.category == "safety"

    @pytest.mark.asyncio
    async def test_evaluate_first_veto_wins(self):
        """多个VetoBidder，第一个拒绝即返回."""
        rl = RuleLayer()
        rl.register(RejectVetoBidder("first", reason="r1", category="safety"))
        rl.register(RejectVetoBidder("second", reason="r2", category="cost"))
        result = await rl.evaluate({})
        assert result.bidder_id == "first"

    @pytest.mark.asyncio
    async def test_evaluate_exception_veto(self):
        """VetoBidder抛异常时保守拒绝."""
        rl = RuleLayer()
        rl.register(ErrorVetoBidder())
        result = await rl.evaluate({})
        assert result is not None
        assert result.category == "error"
        assert result.risk_score == 1.0

    def test_bidders_returns_copy(self):
        rl = RuleLayer()
        rl.register(PassVetoBidder("a"))
        bidders = rl.bidders
        bidders.clear()
        assert len(rl.bidders) == 1  # 原始列表未受影响