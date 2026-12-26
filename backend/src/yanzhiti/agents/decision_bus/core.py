# -*- coding: utf-8 -*-
"""DecisionBus 核心 - 统一参与者接口与四层决策总线.

v3升级（Pipeline Middleware Pattern）：
1. Pipeline Middleware — decide()拆分为可组合的DecisionStage
2. Backpressure — asyncio.Semaphore限制evolution feedback并发
3. Circuit Breaker — WorldModel连续失败后自动熔断
4. DecisionCache — 非veto请求缓存命中
5. CacheStage — 缓存阶段嵌入管道
6. StageMetrics — 管道可观测性
7. Graceful Degradation — 关键/非关键阶段分级
8. Pipeline Metrics — 聚合管道度量

执行顺序（v3）：
VetoStage → CacheStage → WorldModelStage → AuctionStage → EvolutionStage → TelemetryStage
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, List, Optional

logger = logging.getLogger(__name__)


class BidderType(str, Enum):
    """Bidder类型 — 决定注册到哪一层."""
    VETO = "veto"           # RuleLayer
    OPTIMIZER = "optimizer"  # MarketLayer
    EVOLVER = "evolver"      # EvolutionLayer


@dataclass
class Bid:
    """统一报价 — 任何参与决策的实体都提交这个结构."""
    bidder_id: str
    bidder_type: BidderType
    amount: float           # 价格(MarketLayer) / 风险分(RuleLayer) / 适应度(EvolutionLayer)
    confidence: float = 0.0  # 0-1 自信度
    estimated_quality: float = 0.0  # 0-1 预估质量
    reason: str = ""        # 可解释性
    metadata: dict = field(default_factory=dict)


@dataclass
class AuctionOutcome:
    """拍卖结果 — 四层共享."""
    winner_id: str
    winner_bid: Bid
    second_price: float     # Vickrey第二价 / VCG价格
    all_bids: list = field(default_factory=list)
    success: bool = True
    actual_cost: float = 0.0
    actual_quality: float = 0.0


@dataclass
class DecisionReceipt:
    """用户可见的决策收据 — 只暴露3个指标（微信十诫第4条）.

    用户不需要理解Vickrey/四层架构，
    只看到"谁在干活"+"花了多少".
    """
    quality: float = 0.0       # 0-1 预估质量
    latency_ms: float = 0.0    # 实际耗时
    cost_usd: float = 0.0      # 实际成本

    # 以下字段"点击展开"才可见
    winner_id: str = ""
    auction_bids: list = field(default_factory=list)
    veto_checks: list = field(default_factory=list)
    world_model_prediction: Any = None  # v2: 世界模型预测

    def one_liner(self) -> str:
        """Chat回复末尾的一行小字（微信十诫第5条：含蓄）."""
        return f"决策成本 ${self.cost_usd:.4f} | 质量 {self.quality:.0%} | {self.latency_ms:.0f}ms"


class VetoException(Exception):
    """RuleLayer拒绝时抛出 — 安全规则不可绕过."""

    def __init__(self, reason: str, bidder_id: str = ""):
        self.reason = reason
        self.bidder_id = bidder_id
        super().__init__(f"[{bidder_id}] {reason}" if bidder_id else reason)


class Bidder(ABC):
    """统一参与者接口 — 任何参与决策的实体都实现这个接口."""

    @property
    @abstractmethod
    def bidder_id(self) -> str:
        """唯一标识符."""
        ...

    @property
    @abstractmethod
    def bidder_type(self) -> BidderType:
        """Bidder类型 — 决定注册到哪一层."""
        ...

    @abstractmethod
    async def bid(self, context: dict) -> Bid:
        """提交报价/风险分/适应度."""
        ...

    @abstractmethod
    async def execute(self, context: dict) -> Any:
        """执行任务（仅winner被调用）."""
        ...

    @abstractmethod
    async def feedback(self, outcome: AuctionOutcome) -> None:
        """接收拍卖结果反馈，用于自适应学习."""
        ...


# =====================================================================
# v3: Pipeline Middleware Pattern
# =====================================================================

@dataclass
class StageMetric:
    """单个阶段的度量."""
    name: str
    duration_ms: float
    success: bool = True
    error: str = ""


@dataclass
class DecisionContext:
    """决策上下文 — 在管道中传递."""
    context: dict           # 原始用户上下文
    result: Any = None      # 执行结果
    outcome: Optional[AuctionOutcome] = None  # 拍卖结果
    receipt: Optional[DecisionReceipt] = None  # 决策收据
    vetoed: bool = False    # 是否被veto
    veto_result: Optional[Any] = None
    world_model_prediction: Any = None
    start_time: float = 0.0
    from_cache: bool = False  # 是否来自缓存
    stage_metrics: list = field(default_factory=list)  # List[StageMetric]


class DecisionStage(ABC):
    """决策管道阶段 — 可组合、可独立测试."""

    @property
    def critical(self) -> bool:
        """Whether this stage is critical. Non-critical stages catch exceptions and continue."""
        return True

    @abstractmethod
    async def process(self, ctx: DecisionContext) -> DecisionContext:
        """处理一个决策上下文，返回更新后的上下文."""
        ...


class CircuitBreaker:
    """熔断器 — WorldModel连续失败后自动熔断."""

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 60.0):
        self._failure_count = 0
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._last_failure_time = 0.0
        self._state = "closed"  # closed/open/half-open

    @property
    def is_open(self) -> bool:
        if self._state == "open":
            if time.monotonic() - self._last_failure_time > self._recovery_timeout:
                self._state = "half-open"
                return False
            return True
        return False

    def record_success(self):
        self._failure_count = 0
        self._state = "closed"

    def record_failure(self):
        self._failure_count += 1
        self._last_failure_time = time.monotonic()
        if self._failure_count >= self._failure_threshold:
            self._state = "open"

    @property
    def state(self) -> str:
        return self._state

    def get_stats(self) -> dict:
        return {
            "state": self._state,
            "failure_count": self._failure_count,
            "failure_threshold": self._failure_threshold,
        }


class VetoStage(DecisionStage):
    """Layer 1: 规则检查（始终生效，不可绕过）."""

    def __init__(self, rule_layer, eval_collector, insight_collector):
        self._rule_layer = rule_layer
        self._eval_collector = eval_collector
        self._insight_collector = insight_collector

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        veto_result = await self._rule_layer.evaluate(ctx.context)
        if veto_result:
            elapsed_ms = (time.monotonic() - ctx.start_time) * 1000
            ctx.vetoed = True
            ctx.veto_result = veto_result
            ctx.receipt = DecisionReceipt(
                quality=0.0,
                latency_ms=elapsed_ms,
                cost_usd=0.0,
                veto_checks=[veto_result],
            )
            if self._eval_collector:
                self._eval_collector.record_veto(True, veto_result.reason)
            if self._insight_collector:
                self._insight_collector.record_veto_event(veto_result)
        return ctx


class CacheStage(DecisionStage):
    """Cache — 非veto请求缓存命中（微信十诫第9条：环保）."""

    def __init__(self, cache):
        self._cache = cache

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        if ctx.vetoed:
            return ctx

        key = self._cache._cache_key(ctx.context)
        cached = self._cache._cache.get(key)

        if cached and not cached.is_expired(self._cache._ttl):
            self._cache._hits += 1
            # Cache hit — reconstruct result from cached data
            if isinstance(cached.result, dict) and "_cached_result" in cached.result:
                ctx.result = cached.result["_cached_result"]
                ctx.receipt = cached.result.get("_cached_receipt")
                ctx.outcome = cached.result.get("_cached_outcome")
                ctx.from_cache = True
            else:
                ctx.result = cached.result
                ctx.from_cache = True
            return ctx

        self._cache._misses += 1
        return ctx


class WorldModelStage(DecisionStage):
    """Layer 2: 环境仿真+MCTS前瞻（带熔断）."""

    @property
    def critical(self) -> bool:
        return False

    def __init__(self, world_model, market_layer, circuit_breaker, cold_start_threshold, decision_count_fn):
        self._world_model = world_model
        self._market_layer = market_layer
        self._circuit_breaker = circuit_breaker
        self._cold_start_threshold = cold_start_threshold
        self._decision_count_fn = decision_count_fn

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        if ctx.vetoed or ctx.from_cache:
            return ctx
        if not self._world_model:
            return ctx
        if self._decision_count_fn() <= self._cold_start_threshold:
            return ctx
        if self._circuit_breaker.is_open:
            logger.debug("WorldModelStage: circuit breaker open, skipping simulation")
            return ctx

        candidate_actions = []
        for bidder in self._market_layer.bidders:
            try:
                candidate_actions.append({
                    "bidder_id": bidder.bidder_id,
                    "tool_name": ctx.context.get("tool_name", ""),
                })
            except Exception:
                pass

        if candidate_actions:
            try:
                ctx.world_model_prediction = await self._world_model.simulate(ctx.context, candidate_actions)
                ctx.context["_world_model_prediction"] = ctx.world_model_prediction
                self._circuit_breaker.record_success()
            except Exception as e:
                logger.warning("WorldModelStage: simulation failed: %s", e)
                self._circuit_breaker.record_failure()

        return ctx


class AuctionStage(DecisionStage):
    """Layer 3: 市场拍卖 + fallback + retry."""

    def __init__(self, market_layer, economy, insight_collector,
                 rule_layer, receipt_validator, experience_compiler,
                 cold_start_threshold, decision_count_fn):
        self._market_layer = market_layer
        self._economy = economy
        self._insight_collector = insight_collector
        self._rule_layer = rule_layer
        self._receipt_validator = receipt_validator
        self._experience_compiler = experience_compiler
        self._cold_start_threshold = cold_start_threshold
        self._decision_count_fn = decision_count_fn

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        if ctx.vetoed or ctx.from_cache:
            return ctx

        # 冷启动期间用规则fallback
        if self._decision_count_fn() <= self._cold_start_threshold:
            ctx.result = await self._rule_based_fallback(ctx.context)
            elapsed_ms = (time.monotonic() - ctx.start_time) * 1000
            ctx.receipt = DecisionReceipt(
                quality=0.5,
                latency_ms=elapsed_ms,
                cost_usd=0.0,
                winner_id="fallback",
                world_model_prediction=ctx.world_model_prediction,
            )
            return ctx

        # 正常拍卖
        outcome = await self._market_layer.auction(ctx.context)
        result = None
        if outcome and outcome.all_bids:
            # Sort bidders by bid amount (lowest first for Vickrey)
            sorted_bids = sorted(outcome.all_bids, key=lambda b: b.amount)
            for bid in sorted_bids:
                bidder = self._market_layer.get_bidder(bid.bidder_id)
                if bidder is None:
                    continue
                try:
                    result = await bidder.execute(ctx.context)
                    if result is not None:
                        # Success! Use this bidder as the winner
                        outcome.winner_id = bid.bidder_id
                        outcome.winner_bid = bid
                        self._economy.settle(outcome)

                        if self._insight_collector:
                            self._insight_collector.record_auction_event(outcome)

                        # 记录拍卖结果给AntiCollusionBidder
                        for rule_bidder in self._rule_layer._bidders:
                            if hasattr(rule_bidder, "record_auction"):
                                try:
                                    rule_bidder.record_auction(outcome.all_bids, outcome.winner_id)
                                except Exception:
                                    pass

                        # 生成工具执行收据
                        if self._receipt_validator and result:
                            receipt_obj = self._receipt_validator.create_receipt(
                                tool_name=ctx.context.get("tool_name", ""),
                                args=ctx.context.get("args", {}),
                                result=result,
                                executor_id=outcome.winner_id,
                            )
                            ctx.context["_tool_receipt"] = receipt_obj

                        # 记录经验
                        if self._experience_compiler:
                            from .experience_compiler import Experience
                            exp = Experience(
                                context_hash=str(hash(frozenset(ctx.context.get("args", {}).items()))),
                                tool_name=ctx.context.get("tool_name", ""),
                                args_summary=str(ctx.context.get("args", {}))[:100],
                                result_quality=outcome.actual_quality,
                                result_cost=outcome.second_price,
                                was_successful=True,
                                winner_id=outcome.winner_id,
                            )
                            self._experience_compiler.record_experience(exp)

                        break
                except Exception as e:
                    logger.warning("AuctionStage: bidder [%s] execute failed: %s, trying next", bid.bidder_id, e)
                    # Record failed experience
                    if self._experience_compiler:
                        from .experience_compiler import Experience
                        failed_exp = Experience(
                            context_hash=str(hash(frozenset(ctx.context.get("args", {}).items()))),
                            tool_name=ctx.context.get("tool_name", ""),
                            args_summary=str(ctx.context.get("args", {}))[:100],
                            result_quality=0.0,
                            result_cost=bid.amount if hasattr(bid, 'amount') else 0.0,
                            was_successful=False,
                            winner_id=bid.bidder_id,
                        )
                        self._experience_compiler.record_experience(failed_exp)
                    continue

        # 无拍卖结果或所有bidder执行失败时fallback
        if result is None:
            result = await self._rule_based_fallback(ctx.context)

        ctx.result = result
        ctx.outcome = outcome
        elapsed_ms = (time.monotonic() - ctx.start_time) * 1000
        ctx.receipt = DecisionReceipt(
            quality=outcome.actual_quality if outcome else 0.5,
            latency_ms=elapsed_ms,
            cost_usd=outcome.second_price if outcome else 0.0,
            winner_id=outcome.winner_id if outcome else "fallback",
            auction_bids=outcome.all_bids if outcome else [],
            world_model_prediction=ctx.world_model_prediction,
        )
        return ctx

    async def _rule_based_fallback(self, context: dict) -> Any:
        """冷启动期间的规则fallback — 优先使用MarketLayer第一个bidder执行."""
        if self._market_layer.bidders:
            first_bidder = self._market_layer.bidders[0]
            try:
                return await first_bidder.execute(context)
            except Exception as e:
                logger.warning("AuctionStage: fallback bidder [%s] execute failed: %s", first_bidder.bidder_id, e)
        return {"status": "fallback", "tool_name": context.get("tool_name", ""), "result": None}


class EvolutionStage(DecisionStage):
    """Layer 4: 异步进化反馈（带背压）."""

    @property
    def critical(self) -> bool:
        return False

    def __init__(self, evolution_layer, feedback_semaphore, cold_start_threshold, decision_count_fn):
        self._evolution_layer = evolution_layer
        self._feedback_semaphore = feedback_semaphore
        self._cold_start_threshold = cold_start_threshold
        self._decision_count_fn = decision_count_fn
        self._background_tasks: set = set()

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        if ctx.vetoed or ctx.from_cache:
            return ctx
        if self._decision_count_fn() > self._cold_start_threshold:
            task = asyncio.create_task(
                self._schedule_feedback(ctx.context, ctx.result, ctx.outcome)
            )
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
        return ctx

    async def _schedule_feedback(self, context, result, outcome):
        """Schedule feedback with backpressure."""
        async with self._feedback_semaphore:
            await self._evolution_layer.feedback(context, result, outcome=outcome)


class TelemetryStage(DecisionStage):
    """评估/信任/洞察/经验记录."""

    @property
    def critical(self) -> bool:
        return False

    def __init__(self, eval_collector, clio_auditor, experience_compiler,
                 insight_collector, decision_count_fn, sai_monitor=None):
        self._eval_collector = eval_collector
        self._clio_auditor = clio_auditor
        self._experience_compiler = experience_compiler
        self._insight_collector = insight_collector
        self._decision_count_fn = decision_count_fn
        self._sai_monitor = sai_monitor
        self._background_tasks: set = set()

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        if ctx.vetoed:
            return ctx

        # 记录评估指标
        if self._eval_collector and ctx.receipt:
            self._eval_collector.record_decision(
                success=True,
                receipt=ctx.receipt,
            )

        # 记录审计事件
        if self._clio_auditor and ctx.receipt:
            from .trust import AuditEvent
            audit = AuditEvent(
                event_type="decision",
                agent_id=ctx.receipt.winner_id,
                tool_name=ctx.context.get("tool_name", ""),
                success=True,
            )
            self._clio_auditor.record(audit)

        # 记录 SAI 指标（Yann LeCun SAI框架）
        if self._sai_monitor and ctx.receipt:
            elapsed_ms = (time.monotonic() - ctx.start_time) * 1000
            self._sai_monitor.record_task(
                context=ctx.context,
                result={"quality": ctx.receipt.quality},
                success=True,
                cost=ctx.receipt.cost_usd,
                latency_ms=elapsed_ms,
            )

        # 定期尝试编译经验
        if self._experience_compiler and self._decision_count_fn() % 50 == 0:
            new_skills = self._experience_compiler.try_compile()
            if new_skills:
                logger.info("TelemetryStage: compiled %d new skills", len(new_skills))

        # 定期提取四层架构洞察
        if self._insight_collector and self._decision_count_fn() % 10 == 0:
            try:
                # snapshot同步执行（很快），reflect异步不阻塞
                self._insight_collector.take_economy_snapshot()
                task = asyncio.create_task(asyncio.to_thread(self._insight_collector.reflect))
                self._background_tasks.add(task)
                task.add_done_callback(self._background_tasks.discard)
            except Exception as e:
                logger.debug("TelemetryStage: InsightCollector reflect failed: %s", e)

        return ctx


# =====================================================================
# DecisionBus — 四层决策总线
# =====================================================================

class DecisionBus:
    """四层决策总线 — 所有决策的统一入口.

    执行顺序（v3）：
    1. VetoStage: 安全检查（必须通过）
    2. CacheStage: 缓存命中检查
    3. WorldModelStage: 环境仿真+MCTS前瞻（带熔断）
    4. AuctionStage: 拍卖选优（带重试）
    5. EvolutionStage: 进化反馈（异步，带背压）
    6. TelemetryStage: 评估/信任/洞察记录

    冷启动策略（微信十诫第8条）：
    前_cold_start_threshold次决策用规则fallback，积累数据后再开拍卖.
    """

    def __init__(
        self,
        cold_start_threshold: int = 10,
        rent_rate: float = 0.01,
        bankruptcy_threshold: float = 0.0,
        enable_world_model: bool = True,
        enable_experience_compiler: bool = True,
        enable_eval: bool = True,
        enable_trust: bool = True,
    ):
        from .economy import EconomyState
        from .rule_layer import RuleLayer
        from .market_layer import MarketLayer
        from .evolution_layer import EvolutionLayer
        from .cache import DecisionCache
        from .world_model import WorldModelLayer
        from .experience_compiler import ExperienceCompiler
        from .eval import EvalCollector
        from .trust import ReceiptValidator, ClioAuditor

        # 三层核心
        self._rule_layer = RuleLayer()
        self._market_layer = MarketLayer()
        self._evolution_layer = EvolutionLayer()
        self._economy = EconomyState(
            rent_rate=rent_rate,
            bankruptcy_threshold=bankruptcy_threshold,
        )
        self._event_bus: Optional[Any] = None
        self._cache = DecisionCache()

        # v2: WorldModel层
        self._world_model = WorldModelLayer() if enable_world_model else None

        # v2: ExperienceCompiler
        self._experience_compiler = ExperienceCompiler() if enable_experience_compiler else None

        # v2: EvalCollector
        self._eval_collector = EvalCollector() if enable_eval else None

        # v2: Trust层
        self._receipt_validator = ReceiptValidator() if enable_trust else None
        self._clio_auditor = ClioAuditor() if enable_trust else None

        # v2: InsightCollector
        try:
            from evoagent.agents.evolution.introspector import DecisionBusInsightCollector
            self._insight_collector = DecisionBusInsightCollector(self)
        except ImportError:
            self._insight_collector = None

        # v4: SAI Monitor（Yann LeCun SAI框架）
        from .sai_monitor import SAIMonitor
        self._sai_monitor = SAIMonitor(window_size=100)

        # 冷启动计数
        self._decision_count = 0
        self._cold_start_threshold = cold_start_threshold

        # v3: Backpressure
        self._feedback_semaphore = asyncio.Semaphore(10)

        # v3: Circuit Breaker
        self._wm_circuit_breaker = CircuitBreaker()

        # v3: Pipeline metrics
        self._pipeline_metrics: dict[str, dict] = {}  # stage_name -> {count, total_ms, failures}

        # v3: Pipeline stages — 构建一次，复用
        self._stages: list[DecisionStage] = [
            VetoStage(
                rule_layer=self._rule_layer,
                eval_collector=self._eval_collector,
                insight_collector=self._insight_collector,
            ),
            CacheStage(
                cache=self._cache,
            ),
            WorldModelStage(
                world_model=self._world_model,
                market_layer=self._market_layer,
                circuit_breaker=self._wm_circuit_breaker,
                cold_start_threshold=self._cold_start_threshold,
                decision_count_fn=lambda: self._decision_count,
            ),
            AuctionStage(
                market_layer=self._market_layer,
                economy=self._economy,
                insight_collector=self._insight_collector,
                rule_layer=self._rule_layer,
                receipt_validator=self._receipt_validator,
                experience_compiler=self._experience_compiler,
                cold_start_threshold=self._cold_start_threshold,
                decision_count_fn=lambda: self._decision_count,
            ),
            EvolutionStage(
                evolution_layer=self._evolution_layer,
                feedback_semaphore=self._feedback_semaphore,
                cold_start_threshold=self._cold_start_threshold,
                decision_count_fn=lambda: self._decision_count,
            ),
            TelemetryStage(
                eval_collector=self._eval_collector,
                clio_auditor=self._clio_auditor,
                experience_compiler=self._experience_compiler,
                insight_collector=self._insight_collector,
                decision_count_fn=lambda: self._decision_count,
                sai_monitor=self._sai_monitor,
            ),
        ]

    @property
    def economy(self) -> "EconomyState":
        return self._economy

    @property
    def rule_layer(self) -> "RuleLayer":
        return self._rule_layer

    @property
    def market_layer(self) -> "MarketLayer":
        return self._market_layer

    @property
    def evolution_layer(self) -> "EvolutionLayer":
        return self._evolution_layer

    @property
    def world_model(self) -> Optional["WorldModelLayer"]:
        return self._world_model

    @property
    def experience_compiler(self) -> Optional["ExperienceCompiler"]:
        return self._experience_compiler

    @property
    def eval_collector(self) -> Optional["EvalCollector"]:
        return self._eval_collector

    @property
    def receipt_validator(self) -> Optional["ReceiptValidator"]:
        return self._receipt_validator

    @property
    def clio_auditor(self) -> Optional["ClioAuditor"]:
        return self._clio_auditor

    @property
    def insight_collector(self) -> Optional["DecisionBusInsightCollector"]:
        return self._insight_collector

    @property
    def cache(self) -> "DecisionCache":
        return self._cache

    @property
    def circuit_breaker(self) -> CircuitBreaker:
        return self._wm_circuit_breaker

    @property
    def sai_monitor(self) -> "SAIMonitor":
        return self._sai_monitor

    def register_bidder(self, bidder: Bidder) -> None:
        """注册Bidder到对应Layer."""
        if bidder.bidder_type == BidderType.VETO:
            self._rule_layer.register(bidder)
        elif bidder.bidder_type == BidderType.OPTIMIZER:
            self._market_layer.register(bidder)
        elif bidder.bidder_type == BidderType.EVOLVER:
            self._evolution_layer.register(bidder)
        else:
            raise ValueError(f"Unknown bidder_type: {bidder.bidder_type}")

        self._economy.ensure_balance(bidder.bidder_id)
        logger.info("DecisionBus: registered %s bidder [%s]", bidder.bidder_type.value, bidder.bidder_id)

    async def decide(self, context: dict) -> Any:
        """主决策入口 — Pipeline驱动.

        context 必须包含:
        - tool_name: str (正在执行的工具名)
        - args: dict (工具参数)
        """
        self._decision_count += 1
        start_time = time.monotonic()

        # 构建管道上下文
        ctx = DecisionContext(
            context=context,
            start_time=start_time,
        )

        # 依次执行所有Pipeline阶段（带计时和优雅降级）
        for stage in self._stages:
            stage_name = stage.__class__.__name__
            stage_start = time.monotonic()
            try:
                ctx = await stage.process(ctx)
                stage_duration = (time.monotonic() - stage_start) * 1000
                ctx.stage_metrics.append(StageMetric(name=stage_name, duration_ms=stage_duration, success=True))
            except Exception as e:
                stage_duration = (time.monotonic() - stage_start) * 1000
                ctx.stage_metrics.append(StageMetric(name=stage_name, duration_ms=stage_duration, success=False, error=str(e)))
                if stage.critical:
                    raise
                # Non-critical: log and continue
                logger.warning("DecisionBus: non-critical stage [%s] failed: %s", stage_name, e)

            # VetoStage后检查是否被拦截
            if ctx.vetoed:
                await self._emit_event("veto_triggered", ctx.veto_result)
                raise VetoException(ctx.veto_result.reason, ctx.veto_result.bidder_id)

        # Write to cache after pipeline completes (only when context opts in via _cacheable=True)
        if not ctx.vetoed and not ctx.from_cache and ctx.outcome is not None and context.get("_cacheable", False):
            cache_value = {
                "_cached_result": ctx.result,
                "_cached_receipt": ctx.receipt,
                "_cached_outcome": ctx.outcome,
            }
            key = self._cache._cache_key(context)
            from .cache import CachedDecision
            self._cache._cache[key] = CachedDecision(
                result=cache_value,
                timestamp=time.time(),
                cache_key=key,
            )
            if len(self._cache._cache) > self._cache._max_size:
                sorted_keys = sorted(
                    self._cache._cache.keys(),
                    key=lambda k: self._cache._cache[k].timestamp,
                )
                for k in sorted_keys[:len(sorted_keys) // 10]:
                    del self._cache._cache[k]

        # 确保有receipt
        if ctx.receipt is None:
            elapsed_ms = (time.monotonic() - start_time) * 1000
            ctx.receipt = DecisionReceipt(
                quality=0.5,
                latency_ms=elapsed_ms,
                cost_usd=0.0,
                winner_id="fallback",
            )

        # 更新receipt的延迟（可能被缓存命中缩短）
        ctx.receipt.latency_ms = (time.monotonic() - start_time) * 1000

        # 将receipt附加到context供调用方使用
        context["_decision_receipt"] = ctx.receipt

        # 更新聚合管道度量
        for metric in ctx.stage_metrics:
            if metric.name not in self._pipeline_metrics:
                self._pipeline_metrics[metric.name] = {"count": 0, "total_ms": 0.0, "failures": 0}
            self._pipeline_metrics[metric.name]["count"] += 1
            self._pipeline_metrics[metric.name]["total_ms"] += metric.duration_ms
            if not metric.success:
                self._pipeline_metrics[metric.name]["failures"] += 1

        return ctx.result

    async def _emit_event(self, event_type: str, data: Any) -> None:
        """发射决策事件."""
        if self._event_bus is None:
            from .events import DecisionEventBus
            self._event_bus = DecisionEventBus()
        await self._event_bus.emit(event_type, data)

    def get_stats(self) -> dict:
        """获取决策统计."""
        stats = {
            "total_decisions": self._decision_count,
            "cold_start_remaining": max(0, self._cold_start_threshold - self._decision_count),
            "rule_bidders": len(self._rule_layer._bidders),
            "market_bidders": len(self._market_layer._bidders),
            "evolution_bidders": len(self._evolution_layer._bidders),
            "economy_stats": self._economy.get_stats(),
            "cache_stats": self._cache.get_stats(),
            "circuit_breaker": self._wm_circuit_breaker.get_stats(),
            "pipeline_metrics": self._pipeline_metrics,
        }
        if self._world_model:
            stats["world_model_simulations"] = self._world_model.simulation_count
        if self._experience_compiler:
            stats["experience_compiler"] = self._experience_compiler.get_stats()
        if self._eval_collector:
            stats["eval_metrics"] = self._eval_collector.compute_metrics().to_dict()
        if self._receipt_validator:
            stats["trust_stats"] = self._receipt_validator.get_stats()
        if self._insight_collector:
            stats["insight_collector"] = self._insight_collector.get_stats()
        if self._sai_monitor:
            stats["sai_monitor"] = self._sai_monitor.get_stats()
        return stats


class DecisionBusBuilder:
    """DecisionBus构建器 — 灵活配置四层决策总线.

    用法:
        bus = (DecisionBusBuilder()
            .with_cold_start(5)
            .with_rent_rate(0.02)
            .without_world_model()
            .with_bid_timeout(3.0)
            .add_bidder(SafetyVetoBidder())
            .add_bidder(ModelBidder("gpt-4"))
            .build())
    """

    def __init__(self):
        self._cold_start_threshold: int = 10
        self._rent_rate: float = 0.01
        self._bankruptcy_threshold: float = 0.0
        self._enable_world_model: bool = True
        self._enable_experience_compiler: bool = True
        self._enable_eval: bool = True
        self._enable_trust: bool = True
        self._bid_timeout: float = 5.0
        self._execute_timeout: float = 30.0
        self._bidders: list[Bidder] = []

    def with_cold_start(self, threshold: int) -> "DecisionBusBuilder":
        self._cold_start_threshold = threshold
        return self

    def with_rent_rate(self, rate: float) -> "DecisionBusBuilder":
        self._rent_rate = rate
        return self

    def with_bankruptcy_threshold(self, threshold: float) -> "DecisionBusBuilder":
        self._bankruptcy_threshold = threshold
        return self

    def without_world_model(self) -> "DecisionBusBuilder":
        self._enable_world_model = False
        return self

    def without_experience_compiler(self) -> "DecisionBusBuilder":
        self._enable_experience_compiler = False
        return self

    def without_eval(self) -> "DecisionBusBuilder":
        self._enable_eval = False
        return self

    def without_trust(self) -> "DecisionBusBuilder":
        self._enable_trust = False
        return self

    def with_bid_timeout(self, timeout: float) -> "DecisionBusBuilder":
        self._bid_timeout = timeout
        return self

    def with_execute_timeout(self, timeout: float) -> "DecisionBusBuilder":
        self._execute_timeout = timeout
        return self

    def add_bidder(self, bidder: Bidder) -> "DecisionBusBuilder":
        self._bidders.append(bidder)
        return self

    def add_bidders(self, bidders: list[Bidder]) -> "DecisionBusBuilder":
        self._bidders.extend(bidders)
        return self

    def build(self) -> DecisionBus:
        """构建DecisionBus实例."""
        bus = DecisionBus(
            cold_start_threshold=self._cold_start_threshold,
            rent_rate=self._rent_rate,
            bankruptcy_threshold=self._bankruptcy_threshold,
            enable_world_model=self._enable_world_model,
            enable_experience_compiler=self._enable_experience_compiler,
            enable_eval=self._enable_eval,
            enable_trust=self._enable_trust,
        )
        # Set MarketLayer timeouts
        bus._market_layer._bid_timeout = self._bid_timeout
        bus._market_layer._execute_timeout = self._execute_timeout
        # Register bidders
        for bidder in self._bidders:
            bus.register_bidder(bidder)
        return bus


# =====================================================================
# Graph Workflow 阶段图（§1-2 延伸项，对标 Google ADK Graph Workflow 概念）
# =====================================================================
# Google ADK 把 agent 编排显式化为「阶段图」：节点 = 阶段/loop，边 = 流转。
# 本模块把既有的 decision_bus Pipeline（DecisionStage 序列）与 react 的
# loop（reason→act→observe）组合成可序列化的显式阶段图，供调试视图/可视化复用。


@dataclass
class WorkflowNode:
    """阶段图中的一个节点。"""

    id: str
    kind: str  # "stage" | "loop" | "start" | "end"
    label: str
    critical: bool = True


@dataclass
class WorkflowEdge:
    """阶段图的有向边。"""

    src: str
    dst: str
    label: str = ""


@dataclass
class WorkflowGraph:
    """显式编排阶段图。"""

    nodes: List[WorkflowNode] = field(default_factory=list)
    edges: List[WorkflowEdge] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "nodes": [asdict(n) for n in self.nodes],
            "edges": [asdict(e) for e in self.edges],
        }


def build_workflow_graph(
    stages: Optional[List["DecisionStage"]] = None,
    loops: Optional[List[str]] = None,
) -> WorkflowGraph:
    """从 decision_bus 阶段与 react loop 构造显式阶段图。

    Args:
        stages: 决策管道阶段列表（按执行序）。每个阶段 -> 一个 ``stage`` 节点，
            相邻阶段之间连一条边；critical 反映阶段是否可绕过。
        loops:  react 主循环阶段名（如 ["reason", "act", "observe"]），每个
            作为 ``loop`` 节点，并首尾相连形成环。

    Returns:
        可序列化的 :class:`WorkflowGraph`。
    """
    graph = WorkflowGraph()
    graph.nodes.append(WorkflowNode(id="start", kind="start", label="start"))
    graph.nodes.append(WorkflowNode(id="end", kind="end", label="end"))

    prev = "start"
    if stages:
        for idx, st in enumerate(stages):
            nid = f"stage-{idx}:{st.__class__.__name__}"
            node = WorkflowNode(
                id=nid,
                kind="stage",
                label=st.__class__.__name__,
                critical=bool(getattr(st, "critical", True)),
            )
            graph.nodes.append(node)
            graph.edges.append(WorkflowEdge(src=prev, dst=nid, label="next"))
            prev = nid
    if loops:
        for idx, lp in enumerate(loops):
            nid = f"loop-{idx}:{lp}"
            graph.nodes.append(WorkflowNode(id=nid, kind="loop", label=lp))
            graph.edges.append(WorkflowEdge(src=prev, dst=nid, label="enter"))
            prev = nid
        # loop 首尾相连形成环
        loop_ids = [f"loop-{idx}:{lp}" for idx, lp in enumerate(loops)]
        for a, b in zip(loop_ids, loop_ids[1:] + loop_ids[:1]):
            graph.edges.append(WorkflowEdge(src=a, dst=b, label="iterate"))
    graph.edges.append(WorkflowEdge(src=prev, dst="end", label="done"))
    return graph


def decision_bus_workflow_graph(bus: "DecisionBus") -> Optional[WorkflowGraph]:
    """从已构建的 DecisionBus 实例抽取其管道阶段图（用于调试视图）。"""
    stages = getattr(bus, "_stages", None)
    if not stages:
        return None
    return build_workflow_graph(stages=stages)
