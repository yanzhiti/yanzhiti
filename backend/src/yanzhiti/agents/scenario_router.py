# -*- coding: utf-8 -*-
"""场景路由器 / 专家动态路由编排器 —— 借鉴 XINGZIERAI51 core/scenario_router.py。

把用户请求按 Cynefin 域 + 关键词 + （可选）LLM 语义判定，路由到最合适
的已注册 agent/workspace（专家）。YanZhiTi 原先只在"本地 vs 云端 LLM"
之间路由（RoutingChatModel），没有"按任务选专家 agent"的能力；本模块补上
team/group-chat 的 supervisor 动态组队所需的第一步：选对专家。

接入点：``MultiAgentManager.list_loaded_agents()`` + 各 workspace 的
profile（含 description/abilities）。路由器本身零依赖、纯函数式。

v2 重构（借鉴 xingzierai-evoplatform DecisionBus 的 v3 Pipeline 模式）：
    ``route()`` 改用可组合的 ``DecisionPipeline`` 驱动，逻辑拆为
    CynefinStage（域分类）→ RuleScoreStage（规则评分）→ FallbackStage（兜底）。
    每个 Stage 产出 StageMetric，LLM 语义判定由 CircuitBreaker 保护（防止
    语义 judge 故障级联雪崩）。公共接口（RouteResult / ScenarioRouter）保持不变。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .cynefin import CynefinClassifier, CynefinResult, Domain
from .decision.pipeline import (
    CircuitBreaker,
    DecisionContext,
    DecisionPipeline,
    DecisionStage,
    StageMetric,
)

logger = logging.getLogger(__name__)


# 域 → 期望专家能力标签（用于匹配候选 agent 的 profile 关键词）。
_DOMAIN_EXPERT_HINTS: dict[Domain, list[str]] = {
    Domain.SIMPLE: ["通用", "助手", "查询", "assistant", "general"],
    Domain.COMPLICATED: ["工程", "分析", "架构", "诊断", "engineer", "analyst"],
    Domain.COMPLEX: ["规划", "策略", "协调", "leader", "planner", "orchestrator"],
    Domain.CHAOTIC: ["运维", "应急", "sre", "incident", "ops"],
}


@dataclass
class Candidate:
    """一个可选路由目标（对应一个已加载/可加载的 workspace）。"""

    agent_id: str
    description: str = ""
    abilities: list[str] = field(default_factory=list)

    def text(self) -> str:
        return " ".join([self.agent_id, self.description, *self.abilities]).lower()


@dataclass
class RouteResult:
    domain: Domain
    domain_confidence: float
    selected: Optional[str]
    ranked: list[tuple[str, float]] = field(default_factory=list)
    method: str = "keyword"
    metrics: list[StageMetric] = field(default_factory=list)  # 新增：管道阶段度量

    def __bool__(self) -> bool:
        return self.selected is not None


# ─── Pipeline Stages ───────────────────────────────────────────
class _CynefinStage(DecisionStage):
    """Layer 1: Cynefin 域分类（LLM 语义判定由 CircuitBreaker 保护）。"""

    critical = False  # 分类失败不应阻断整条路由

    def __init__(self, classifier: CynefinClassifier, breaker: CircuitBreaker):
        self._classifier = classifier
        self._breaker = breaker

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        text = ctx.context.get("text", "")
        if self._breaker.is_open:
            # 熔断期间退化为纯关键词分类，不调 LLM judge
            ctx.context["_cynefin"] = self._classifier.classify(text, skip_llm=True)
            ctx.context["_cynefin_breaker_open"] = True
            return ctx
        # 注意：CynefinClassifier.classify 内部会吞掉 LLM judge 异常并退化为兜底，
        # 因此这里不能依赖异常传播判断 LLM 是否成功，而用返回的 method 字段。
        # 仅当关键词无法区分（需要 LLM）时才用 breaker 跟踪 LLM 健康度，
        # 避免纯关键词命中场景误伤熔断器。
        needs_llm = self._keyword_ambiguous(text)
        result = self._classifier.classify(text)
        ctx.context["_cynefin"] = result
        if needs_llm:
            if result.method == "llm":
                self._breaker.record_success()
            else:
                # LLM judge 未成功贡献（异常/返回 None/被 skip）→ 记一次失败以驱动熔断
                self._breaker.record_failure()
                if self._breaker.is_open:
                    ctx.context["_cynefin"] = self._classifier.classify(text, skip_llm=True)
                    ctx.context["_cynefin_breaker_open"] = True
        return ctx

    @staticmethod
    def _keyword_ambiguous(text: str) -> bool:
        from .cynefin import _KEYWORDS

        text_l = text.lower()
        for kws in _KEYWORDS.values():
            for kw in kws:
                if kw.lower() in text_l:
                    return False
        return True


class _RuleScoreStage(DecisionStage):
    """Layer 2: 规则评分 — 对每个候选按域期望标签 + 文本命中打分。"""

    critical = True

    def __init__(self, candidates: list[Candidate]):
        self._candidates = candidates

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        cynefin: CynefinResult = ctx.context["_cynefin"]
        domain = cynefin.domain
        text_l = ctx.context.get("text", "").lower()
        hints = _DOMAIN_EXPERT_HINTS.get(domain, [])

        ranked: list[tuple[str, float]] = []
        for cand in self._candidates:
            ranked.append((cand.agent_id, self._score(cand, domain, hints, text_l)))
        ranked.sort(key=lambda x: x[1], reverse=True)
        ctx.context["_ranked"] = ranked
        return ctx

    @staticmethod
    def _score(cand: Candidate, domain: Domain, hints: list[str], text_l: str) -> float:
        s = 0.0
        ctext = cand.text()
        for h in hints:
            if h.lower() in ctext:
                s += 0.4
        for tok in re.findall(r"[\w\u4e00-\u9fff]{2,}", text_l):
            if tok in ctext:
                s += 0.1
        return s


class _FallbackStage(DecisionStage):
    """Layer 3: 兜底 — 无候选 / 最高分过低时 selected=None。"""

    critical = True

    def __init__(self, min_score: float = 0.0):
        self._min_score = min_score

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        cynefin: CynefinResult = ctx.context["_cynefin"]
        ranked: list[tuple[str, float]] = ctx.context.get("_ranked", [])
        selected = ranked[0][0] if ranked and ranked[0][1] > self._min_score else None
        ctx.result = RouteResult(
            domain=cynefin.domain,
            domain_confidence=cynefin.confidence,
            selected=selected,
            ranked=ranked,
            method=cynefin.method,
        )
        return ctx


class ScenarioRouter:
    """根据 Cynefin 域把请求路由到最匹配的专家 agent。

    内部由 ``DecisionPipeline`` 驱动（CynefinStage → RuleScoreStage →
    FallbackStage），对调用方接口不变。
    """

    def __init__(
        self,
        candidates: list[Candidate] | None = None,
        llm_judge: Optional[Callable[[str], Optional[Domain]]] = None,
        min_score: float = 0.0,
        breaker_failure_threshold: int = 5,
        breaker_recovery_timeout: float = 60.0,
    ) -> None:
        self._classifier = CynefinClassifier(llm_judge=llm_judge)
        self._candidates: list[Candidate] = candidates or []
        self._min_score = min_score
        self._breaker = CircuitBreaker(breaker_failure_threshold, breaker_recovery_timeout)

    def set_candidates(self, candidates: list[Candidate]) -> None:
        self._candidates = candidates

    def _build_pipeline(self) -> DecisionPipeline:
        return DecisionPipeline(
            [
                _CynefinStage(self._classifier, self._breaker),
                _RuleScoreStage(self._candidates),
                _FallbackStage(self._min_score),
            ],
            name="scenario_route",
        )

    def route(self, text: str) -> RouteResult:
        pipe = self._build_pipeline()
        ctx = DecisionContext(context={"text": text})
        ctx = pipe.run_sync(ctx)
        result = ctx.result
        if isinstance(result, RouteResult):
            result.metrics = ctx.stage_metrics
            return result
        # 极端兜底：管道异常也应返回可用结果
        logger.error("ScenarioRouter: 管道未产出 RouteResult，退化返回")
        cynefin = ctx.context.get("_cynefin") or self._classifier.classify(text, skip_llm=True)
        return RouteResult(
            domain=cynefin.domain,
            domain_confidence=cynefin.confidence,
            selected=None,
            ranked=ctx.context.get("_ranked", []),
            method=cynefin.method,
            metrics=ctx.stage_metrics,
        )


__all__ = ["Candidate", "RouteResult", "ScenarioRouter", "StageMetric"]
