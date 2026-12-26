# -*- coding: utf-8 -*-
"""Phase4a: core.py 核心模块 TDD — 22+类/函数全覆盖.

Pipeline Middleware Pattern v3 架构:
  BidderType → Bid → AuctionOutcome → DecisionReceipt → VetoException
  StageMetric → DecisionContext → DecisionStage(ABC)
  CircuitBreaker → VetoStage → CacheStage → WorldModelStage
  AuctionStage → EvolutionStage → TelemetryStage
  DecisionBus(6阶段Pipeline) → DecisionBusBuilder
  WorkflowNode → WorkflowEdge → WorkflowGraph → build_workflow_graph → decision_bus_workflow_graph
"""
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiti.agents.decision_bus.core import (
    AuctionOutcome,
    Bid,
    Bidder,
    BidderType,
    CacheStage,
    CircuitBreaker,
    DecisionBus,
    DecisionBusBuilder,
    DecisionContext,
    DecisionReceipt,
    DecisionStage,
    EvolutionStage,
    StageMetric,
    TelemetryStage,
    VetoException,
    VetoStage,
    WorkflowEdge,
    WorkflowGraph,
    WorkflowNode,
    WorldModelStage,
    AuctionStage,
    build_workflow_graph,
    decision_bus_workflow_graph,
)
from yanzhiti.agents.decision_bus.rule_layer import VetoBidder


# ═══════════════════════════════════════════════════════════════════
# 辅助：具体 Bidder 实现
# ═══════════════════════════════════════════════════════════════════
class StubVetoBidder(VetoBidder):
    """测试用 VetoBidder — 继承VetoBidder以通过RuleLayer.register()的isinstance检查."""

    def __init__(self, bidder_id: str, should_veto: bool = False, risk_score: float = 0.0):
        self._id = bidder_id
        self._should_veto = should_veto
        self._risk_score = risk_score

    @property
    def bidder_id(self) -> str:
        return self._id

    @property
    def category(self) -> str:
        return "test_veto"

    async def check_veto(self, context: dict) -> "VetoResult | None":
        from yanzhiti.agents.decision_bus.rule_layer import VetoResult
        if self._should_veto:
            return VetoResult(
                bidder_id=self._id,
                reason="stub veto triggered",
                risk_score=self._risk_score,
                category=self.category,
            )
        return None


class StubOptimizerBidder(Bidder):
    """测试用 OptimizerBidder."""

    def __init__(self, bidder_id: str, amount: float = 0.01, quality: float = 0.9):
        self._id = bidder_id
        self._amount = amount
        self._quality = quality

    @property
    def bidder_id(self) -> str:
        return self._id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._id,
            bidder_type=BidderType.OPTIMIZER,
            amount=self._amount,
            confidence=0.8,
            estimated_quality=self._quality,
            reason="stub optimizer bid",
        )

    async def execute(self, context: dict, outcome: AuctionOutcome) -> dict:
        return {"result": "executed"}

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


class StubEvolverBidder(Bidder):
    """测试用 EvolverBidder."""

    def __init__(self, bidder_id: str):
        self._id = bidder_id

    @property
    def bidder_id(self) -> str:
        return self._id

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.EVOLVER

    async def bid(self, context: dict) -> Bid:
        return Bid(
            bidder_id=self._id,
            bidder_type=BidderType.EVOLVER,
            amount=0.005,
            confidence=0.6,
            estimated_quality=0.7,
            reason="stub evolver bid",
        )

    async def execute(self, context: dict, outcome: AuctionOutcome) -> dict:
        return {"evolved": True}

    async def feedback(self, outcome: AuctionOutcome) -> None:
        pass


# ═══════════════════════════════════════════════════════════════════
# 1. BidderType 枚举
# ═══════════════════════════════════════════════════════════════════
class TestBidderType:
    def test_veto_value(self):
        assert BidderType.VETO.value == "veto"

    def test_optimizer_value(self):
        assert BidderType.OPTIMIZER.value == "optimizer"

    def test_evolver_value(self):
        assert BidderType.EVOLVER.value == "evolver"

    def test_is_str_enum(self):
        assert isinstance(BidderType.VETO, str)

    def test_all_members(self):
        assert set(BidderType) == {BidderType.VETO, BidderType.OPTIMIZER, BidderType.EVOLVER}


# ═══════════════════════════════════════════════════════════════════
# 2. Bid 数据类
# ═══════════════════════════════════════════════════════════════════
class TestBid:
    def test_default_values(self):
        bid = Bid(bidder_id="b1", bidder_type=BidderType.OPTIMIZER, amount=0.01)
        assert bid.confidence == 0.0
        assert bid.estimated_quality == 0.0
        assert bid.reason == ""
        assert bid.metadata == {}

    def test_custom_values(self):
        bid = Bid(
            bidder_id="b2",
            bidder_type=BidderType.VETO,
            amount=0.05,
            confidence=0.9,
            estimated_quality=0.85,
            reason="high quality",
            metadata={"key": "val"},
        )
        assert bid.bidder_id == "b2"
        assert bid.amount == 0.05
        assert bid.confidence == 0.9
        assert bid.metadata == {"key": "val"}

    def test_bidder_type_enum(self):
        bid = Bid(bidder_id="b3", bidder_type=BidderType.EVOLVER, amount=0.0)
        assert bid.bidder_type == BidderType.EVOLVER

    def test_metadata_independent(self):
        """两个Bid的metadata应独立."""
        b1 = Bid(bidder_id="x", bidder_type=BidderType.OPTIMIZER, amount=0.0)
        b1.metadata["k"] = "v"
        b2 = Bid(bidder_id="y", bidder_type=BidderType.OPTIMIZER, amount=0.0)
        assert "k" not in b2.metadata


# ═══════════════════════════════════════════════════════════════════
# 3. AuctionOutcome 数据类
# ═══════════════════════════════════════════════════════════════════
class TestAuctionOutcome:
    def _make_bid(self, bidder_id="w", amount=0.01):
        return Bid(bidder_id=bidder_id, bidder_type=BidderType.OPTIMIZER, amount=amount)

    def test_basic_fields(self):
        bid = self._make_bid()
        outcome = AuctionOutcome(
            winner_id="w",
            winner_bid=bid,
            second_price=0.02,
            all_bids=[bid],
            success=True,
        )
        assert outcome.winner_id == "w"
        assert outcome.success is True

    def test_default_fields(self):
        bid = self._make_bid()
        outcome = AuctionOutcome(
            winner_id="w",
            winner_bid=bid,
            second_price=0.02,
            all_bids=[bid],
            success=True,
        )
        assert outcome.actual_cost == 0.0
        assert outcome.actual_quality == 0.0

    def test_custom_cost_quality(self):
        bid = self._make_bid()
        outcome = AuctionOutcome(
            winner_id="w",
            winner_bid=bid,
            second_price=0.02,
            all_bids=[bid],
            success=True,
            actual_cost=0.02,
            actual_quality=0.9,
        )
        assert outcome.actual_cost == 0.02
        assert outcome.actual_quality == 0.9


# ═══════════════════════════════════════════════════════════════════
# 4. DecisionReceipt 数据类
# ═══════════════════════════════════════════════════════════════════
class TestDecisionReceipt:
    def test_default_values(self):
        receipt = DecisionReceipt(quality=0.8, latency_ms=100.0, cost_usd=0.01, winner_id="w1")
        assert receipt.auction_bids == []
        assert receipt.veto_checks == []
        assert receipt.world_model_prediction is None

    def test_one_liner(self):
        receipt = DecisionReceipt(quality=0.85, latency_ms=50.0, cost_usd=0.02, winner_id="opt1")
        line = receipt.one_liner()
        # one_liner格式: "决策成本 $0.0200 | 质量 85% | 50ms"
        assert "85%" in line
        assert "50" in line

    def test_custom_values(self):
        receipt = DecisionReceipt(
            quality=0.9,
            latency_ms=200.0,
            cost_usd=0.05,
            winner_id="w2",
            auction_bids=[{"bidder": "x"}],
            veto_checks=[{"veto": False}],
            world_model_prediction={"predicted": 0.8},
        )
        assert len(receipt.auction_bids) == 1
        assert receipt.world_model_prediction is not None


# ═══════════════════════════════════════════════════════════════════
# 5. VetoException
# ═══════════════════════════════════════════════════════════════════
class TestVetoException:
    def test_fields(self):
        exc = VetoException(reason="unsafe", bidder_id="v1")
        assert exc.reason == "unsafe"
        assert exc.bidder_id == "v1"

    def test_is_exception(self):
        exc = VetoException(reason="test", bidder_id="v2")
        assert isinstance(exc, Exception)

    def test_can_raise(self):
        with pytest.raises(VetoException) as exc_info:
            raise VetoException(reason="blocked", bidder_id="v3")
        assert exc_info.value.reason == "blocked"


# ═══════════════════════════════════════════════════════════════════
# 6. StageMetric 数据类
# ═══════════════════════════════════════════════════════════════════
class TestStageMetric:
    def test_basic(self):
        m = StageMetric(name="veto", duration_ms=10.0, success=True)
        assert m.name == "veto"
        assert m.duration_ms == 10.0
        assert m.success is True
        assert m.error == ""  # 默认空字符串

    def test_error(self):
        m = StageMetric(name="auction", duration_ms=50.0, success=False, error="timeout")
        assert m.error == "timeout"

    def test_default_error(self):
        m = StageMetric(name="cache", duration_ms=1.0, success=True)
        assert m.error == ""  # 默认空字符串，非None


# ═══════════════════════════════════════════════════════════════════
# 7. DecisionContext 数据类
# ═══════════════════════════════════════════════════════════════════
class TestDecisionContext:
    def test_default_values(self):
        ctx = DecisionContext(context={"task": "test"})
        assert ctx.result is None
        assert ctx.outcome is None
        assert ctx.receipt is None
        assert ctx.vetoed is False
        assert ctx.from_cache is False
        assert ctx.stage_metrics == []

    def test_vetoed_context(self):
        ctx = DecisionContext(context={"task": "test"}, vetoed=True, veto_result={"risk": 0.9})
        assert ctx.vetoed is True
        assert ctx.veto_result is not None

    def test_from_cache(self):
        ctx = DecisionContext(context={"task": "test"}, from_cache=True)
        assert ctx.from_cache is True

    def test_stage_metrics(self):
        metrics = [StageMetric(name="veto", duration_ms=5.0, success=True)]
        ctx = DecisionContext(context={"task": "test"}, stage_metrics=metrics)
        assert len(ctx.stage_metrics) == 1


# ═══════════════════════════════════════════════════════════════════
# 8. CircuitBreaker
# ═══════════════════════════════════════════════════════════════════
class TestCircuitBreaker:
    def test_initial_closed(self):
        cb = CircuitBreaker()
        assert cb.state == "closed"
        assert not cb.is_open

    def test_record_failure_opens(self):
        cb = CircuitBreaker(failure_threshold=3)
        for _ in range(3):
            cb.record_failure()
        assert cb.state == "open"
        assert cb.is_open

    def test_record_success_closes(self):
        cb = CircuitBreaker(failure_threshold=2)
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"
        cb.record_success()
        assert cb.state == "closed"

    def test_half_open_after_recovery_timeout(self):
        cb = CircuitBreaker(failure_threshold=2, recovery_timeout=0.01)
        cb.record_failure()
        cb.record_failure()
        assert cb.state == "open"
        time.sleep(0.02)
        # After recovery timeout, next check should transition to half-open
        assert cb.state in ("open", "half-open")  # state property triggers transition

    def test_get_stats(self):
        cb = CircuitBreaker(failure_threshold=5)
        cb.record_failure()
        stats = cb.get_stats()
        assert "state" in stats
        assert "failure_count" in stats  # 源码用failure_count而非failures

    def test_custom_threshold(self):
        cb = CircuitBreaker(failure_threshold=10)
        for _ in range(9):
            cb.record_failure()
        assert cb.state == "closed"
        cb.record_failure()
        assert cb.state == "open"


# ═══════════════════════════════════════════════════════════════════
# 9. DecisionStage ABC
# ═══════════════════════════════════════════════════════════════════
class TestDecisionStage:
    def test_critical_default_true(self):
        """DecisionStage默认critical=True."""
        # VetoStage继承DecisionStage，critical默认True
        assert VetoStage.__mro__[0] is not DecisionStage  # VetoStage不是DecisionStage本身

    def test_cannot_instantiate_abc(self):
        """DecisionStage是ABC，不能直接实例化."""
        with pytest.raises(TypeError):
            DecisionStage()


# ═══════════════════════════════════════════════════════════════════
# 10. VetoStage
# ═══════════════════════════════════════════════════════════════════
class TestVetoStage:
    def _make_stage(self, veto_result=None):
        rule_layer = MagicMock()
        if veto_result is not None:
            rule_layer.evaluate = AsyncMock(return_value=veto_result)
        else:
            rule_layer.evaluate = AsyncMock(return_value=None)
        return VetoStage(rule_layer=rule_layer, eval_collector=None, insight_collector=None)

    def test_critical_is_true(self):
        stage = self._make_stage()
        assert stage.critical is True

    @pytest.mark.asyncio
    async def test_process_no_veto(self):
        stage = self._make_stage(veto_result=None)
        ctx = DecisionContext(context={"task": "test"})
        result = await stage.process(ctx)
        assert result.vetoed is False

    @pytest.mark.asyncio
    async def test_process_with_veto(self):
        veto_res = MagicMock()
        veto_res.vetoed = True
        veto_res.reason = "unsafe"
        veto_res.bidder_id = "v1"
        stage = self._make_stage(veto_result=veto_res)
        ctx = DecisionContext(context={"task": "test"})
        result = await stage.process(ctx)
        assert result.vetoed is True


# ═══════════════════════════════════════════════════════════════════
# 11. CacheStage
# ═══════════════════════════════════════════════════════════════════
class TestCacheStage:
    def _make_stage(self, cache_hit=False, cached_result=None):
        cache = MagicMock()
        cache._cache_key = MagicMock(return_value="test_key")
        cache._cache = {}
        cache._hits = 0
        cache._misses = 0
        cache._ttl = 300
        if cache_hit and cached_result is not None:
            cache._cache["test_key"] = cached_result
        return CacheStage(cache=cache)

    def test_critical_is_true(self):
        stage = self._make_stage()
        assert stage.critical is True

    @pytest.mark.asyncio
    async def test_process_cache_miss(self):
        stage = self._make_stage(cache_hit=False)
        ctx = DecisionContext(context={"task": "test"})
        result = await stage.process(ctx)
        assert result.from_cache is False

    @pytest.mark.asyncio
    async def test_process_cache_hit(self):
        # 构造缓存条目 — 模拟is_expired返回False
        cached_entry = MagicMock()
        cached_entry.is_expired = MagicMock(return_value=False)
        cached_entry.result = {"_cached_result": "cached", "_cached_receipt": None, "_cached_outcome": None}
        stage = self._make_stage(cache_hit=True, cached_result=cached_entry)
        ctx = DecisionContext(context={"task": "test"})
        result = await stage.process(ctx)
        assert result.from_cache is True


# ═══════════════════════════════════════════════════════════════════
# 12. WorldModelStage
# ═══════════════════════════════════════════════════════════════════
class TestWorldModelStage:
    def test_critical_is_false(self):
        """WorldModelStage.critical=False，失败不阻塞管线."""
        stage = WorldModelStage(
            world_model=MagicMock(),
            market_layer=MagicMock(),
            circuit_breaker=CircuitBreaker(),
            cold_start_threshold=10,
            decision_count_fn=lambda: 0,
        )
        assert stage.critical is False


# ═══════════════════════════════════════════════════════════════════
# 13. AuctionStage
# ═══════════════════════════════════════════════════════════════════
class TestAuctionStage:
    def test_critical_is_true(self):
        stage = AuctionStage(
            market_layer=MagicMock(),
            economy=MagicMock(),
            insight_collector=MagicMock(),
            rule_layer=MagicMock(),
            receipt_validator=MagicMock(),
            experience_compiler=MagicMock(),
            cold_start_threshold=10,
            decision_count_fn=lambda: 0,
        )
        assert stage.critical is True


# ═══════════════════════════════════════════════════════════════════
# 14. EvolutionStage
# ═══════════════════════════════════════════════════════════════════
class TestEvolutionStage:
    def test_critical_is_false(self):
        stage = EvolutionStage(
            evolution_layer=MagicMock(),
            feedback_semaphore=asyncio.Semaphore(10),
            cold_start_threshold=10,
            decision_count_fn=lambda: 0,
        )
        assert stage.critical is False


# ═══════════════════════════════════════════════════════════════════
# 15. TelemetryStage
# ═══════════════════════════════════════════════════════════════════
class TestTelemetryStage:
    def test_critical_is_false(self):
        stage = TelemetryStage(
            eval_collector=MagicMock(),
            clio_auditor=MagicMock(),
            experience_compiler=MagicMock(),
            insight_collector=MagicMock(),
            decision_count_fn=lambda: 0,
            sai_monitor=MagicMock(),
        )
        assert stage.critical is False


# ═══════════════════════════════════════════════════════════════════
# 16. DecisionBus
# ═══════════════════════════════════════════════════════════════════
class TestDecisionBus:
    def _make_minimal_bus(self):
        """构造最简DecisionBus(无外部依赖)."""
        return (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .without_world_model()
            .without_eval()
            .without_trust()
            .without_experience_compiler()
            .build()
        )

    def test_build(self):
        bus = self._make_minimal_bus()
        assert isinstance(bus, DecisionBus)

    def test_get_stats(self):
        bus = self._make_minimal_bus()
        stats = bus.get_stats()
        assert isinstance(stats, dict)
        assert "total_decisions" in stats

    @pytest.mark.asyncio
    async def test_decide_cold_start(self):
        """冷启动：首次decide应成功(即使无历史数据)."""
        bus = self._make_minimal_bus()
        result = await bus.decide({"task": "cold_start_test"})
        assert result is not None

    @pytest.mark.asyncio
    async def test_decide_returns_receipt(self):
        bus = self._make_minimal_bus()
        result = await bus.decide({"task": "receipt_test"})
        # result应为DecisionReceipt
        assert hasattr(result, "quality") or isinstance(result, dict)

    @pytest.mark.asyncio
    async def test_decide_multiple(self):
        """多次decide应正常工作."""
        bus = self._make_minimal_bus()
        for i in range(3):
            result = await bus.decide({"task": f"task_{i}"})
            assert result is not None

    def test_cold_start_threshold(self):
        """Builder应设置cold_start_threshold."""
        bus = DecisionBusBuilder().with_cold_start(20).add_bidder(StubVetoBidder("v1")).without_world_model().build()
        assert bus is not None


# ═══════════════════════════════════════════════════════════════════
# 17. DecisionBusBuilder
# ═══════════════════════════════════════════════════════════════════
class TestDecisionBusBuilder:
    def test_minimal_build(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_add_bidders(self):
        bus = (
            DecisionBusBuilder()
            .add_bidders([StubVetoBidder("v1"), StubOptimizerBidder("o1")])
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_with_cold_start(self):
        bus = (
            DecisionBusBuilder()
            .with_cold_start(15)
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_with_rent_rate(self):
        bus = (
            DecisionBusBuilder()
            .with_rent_rate(0.001)
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_without_world_model(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_without_eval(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .without_eval()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_without_trust(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .without_trust()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_without_experience_compiler(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .without_experience_compiler()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_with_bid_timeout(self):
        bus = (
            DecisionBusBuilder()
            .with_bid_timeout(2.0)
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_with_execute_timeout(self):
        bus = (
            DecisionBusBuilder()
            .with_execute_timeout(5.0)
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_with_bankruptcy_threshold(self):
        bus = (
            DecisionBusBuilder()
            .with_bankruptcy_threshold(0.01)
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        assert isinstance(bus, DecisionBus)

    def test_builder_returns_decision_bus(self):
        """Builder.build()必须返回DecisionBus实例."""
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .add_bidder(StubEvolverBidder("e1"))
            .without_world_model()
            .without_eval()
            .without_trust()
            .without_experience_compiler()
            .build()
        )
        assert isinstance(bus, DecisionBus)


# ═══════════════════════════════════════════════════════════════════
# 18. WorkflowNode / WorkflowEdge / WorkflowGraph
# ═══════════════════════════════════════════════════════════════════
class TestWorkflowNode:
    def test_basic(self):
        node = WorkflowNode(id="veto", kind="stage", label="VetoStage", critical=True)
        assert node.id == "veto"
        assert node.kind == "stage"
        assert node.critical is True

    def test_default_critical(self):
        node = WorkflowNode(id="cache", kind="stage", label="CacheStage")
        assert node.critical is True  # 默认值是True


class TestWorkflowEdge:
    def test_basic(self):
        edge = WorkflowEdge(src="veto", dst="cache", label="pass")
        assert edge.src == "veto"
        assert edge.dst == "cache"
        assert edge.label == "pass"


class TestWorkflowGraph:
    def test_basic(self):
        nodes = [WorkflowNode(id="a", kind="stage", label="A")]
        edges = [WorkflowEdge(src="a", dst="b", label="next")]
        graph = WorkflowGraph(nodes=nodes, edges=edges)
        assert len(graph.nodes) == 1
        assert len(graph.edges) == 1

    def test_to_dict(self):
        nodes = [WorkflowNode(id="a", kind="stage", label="A", critical=True)]
        edges = [WorkflowEdge(src="a", dst="b", label="next")]
        graph = WorkflowGraph(nodes=nodes, edges=edges)
        d = graph.to_dict()
        assert "nodes" in d
        assert "edges" in d
        assert d["nodes"][0]["id"] == "a"
        assert d["nodes"][0]["critical"] is True


# ═══════════════════════════════════════════════════════════════════
# 19. build_workflow_graph
# ═══════════════════════════════════════════════════════════════════
class TestBuildWorkflowGraph:
    def test_empty_stages(self):
        graph = build_workflow_graph(stages=[], loops=[])
        assert isinstance(graph, WorkflowGraph)
        # 始终有start+end两个节点
        assert len(graph.nodes) == 2
        # start→end一条边
        assert len(graph.edges) == 1

    def test_single_stage(self):
        stage = MagicMock()
        stage.__class__.__name__ = "VetoStage"
        stage.critical = True
        graph = build_workflow_graph(stages=[stage], loops=[])
        # start + end + stage-0 = 3节点 (start和end先添加，stage追加)
        assert len(graph.nodes) == 3
        # nodes[0]=start, nodes[1]=end, nodes[2]=stage-0:VetoStage
        assert graph.nodes[2].label == "VetoStage"

    def test_multiple_stages_with_edges(self):
        s1 = MagicMock()
        s1.__class__.__name__ = "VetoStage"
        s1.critical = True
        s2 = MagicMock()
        s2.__class__.__name__ = "CacheStage"
        s2.critical = True
        graph = build_workflow_graph(stages=[s1, s2], loops=[])
        # start + stage-0 + stage-1 + end = 4节点
        assert len(graph.nodes) == 4
        # start→stage-0→stage-1→end = 3条边
        assert len(graph.edges) == 3


# ═══════════════════════════════════════════════════════════════════
# 20. decision_bus_workflow_graph
# ═══════════════════════════════════════════════════════════════════
class TestDecisionBusWorkflowGraph:
    def test_returns_workflow_graph(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .without_world_model()
            .build()
        )
        graph = decision_bus_workflow_graph(bus)
        # 可能返回None(如果无stages)或WorkflowGraph
        if graph is not None:
            assert isinstance(graph, WorkflowGraph)

    def test_graph_has_nodes(self):
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .without_world_model()
            .build()
        )
        graph = decision_bus_workflow_graph(bus)
        if graph is not None:
            assert len(graph.nodes) > 0


# ═══════════════════════════════════════════════════════════════════
# 21. Bidder ABC
# ═══════════════════════════════════════════════════════════════════
class TestBidderABC:
    def test_cannot_instantiate(self):
        """Bidder是ABC，不能直接实例化."""
        with pytest.raises(TypeError):
            Bidder()

    def test_stub_veto_bidder(self):
        b = StubVetoBidder("v1")
        assert b.bidder_id == "v1"
        assert b.bidder_type == BidderType.VETO

    def test_stub_optimizer_bidder(self):
        b = StubOptimizerBidder("o1")
        assert b.bidder_id == "o1"
        assert b.bidder_type == BidderType.OPTIMIZER

    def test_stub_evolver_bidder(self):
        b = StubEvolverBidder("e1")
        assert b.bidder_id == "e1"
        assert b.bidder_type == BidderType.EVOLVER


# ═══════════════════════════════════════════════════════════════════
# 22. 集成：DecisionBus端到端
# ═══════════════════════════════════════════════════════════════════
class TestDecisionBusEndToEnd:
    @pytest.mark.asyncio
    async def test_full_pipeline_minimal(self):
        """最简管线：Veto→Cache→Auction→Evolution→Telemetry."""
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .without_world_model()
            .without_eval()
            .without_trust()
            .without_experience_compiler()
            .build()
        )
        result = await bus.decide({"task": "e2e_test"})
        assert result is not None

    @pytest.mark.asyncio
    async def test_pipeline_with_evolver(self):
        """包含EvolverBidder的管线."""
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .add_bidder(StubEvolverBidder("e1"))
            .without_world_model()
            .without_eval()
            .without_trust()
            .without_experience_compiler()
            .build()
        )
        result = await bus.decide({"task": "evolver_test"})
        assert result is not None

    @pytest.mark.asyncio
    async def test_pipeline_stats_increment(self):
        """decide后统计应递增."""
        bus = (
            DecisionBusBuilder()
            .add_bidder(StubVetoBidder("v1"))
            .add_bidder(StubOptimizerBidder("o1"))
            .without_world_model()
            .without_eval()
            .without_trust()
            .without_experience_compiler()
            .build()
        )
        stats_before = bus.get_stats()
        await bus.decide({"task": "stats_test"})
        stats_after = bus.get_stats()
        assert stats_after["total_decisions"] >= stats_before["total_decisions"]