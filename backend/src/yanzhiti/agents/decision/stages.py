# -*- coding: utf-8 -*-
"""决策阶段实现 — 基于 Pipeline 的可插拔 Cache / Veto / Telemetry 阶段。

借鉴 xingzierai-evoplatform 的 DecisionBus stages 架构，但去掉对市场/生态/LLM
的重依赖。每个 Stage 零外部依赖，可直接插入 ``DecisionPipeline`` 使用。

用法::

    from yanzhiti.agents.decision import DecisionPipeline
    from yanzhiti.agents.decision.stages import CacheStage, VetoStage, TelemetryStage

    pipe = DecisionPipeline([
        VetoStage([my_safety_bidder]),
        CacheStage(cache),
        my_business_stage,
        TelemetryStage(),
    ])
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .pipeline import DecisionContext, DecisionStage
from .cache import DecisionCache

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------
# CacheStage
# ---------------------------------------------------------------

class CacheStage(DecisionStage):
    """缓存阶段 — 把 DecisionCache 包装成管道阶段。

    管道的第二阶段（Veto 之后）：缓存命中直接返回，后续阶段跳过。
    缓存写入在管道完成后进行。

    >>> cache = DecisionCache(ttl_seconds=300)
    >>> stage = CacheStage(cache, cache_key_fn=my_key_fn)
    """

    def __init__(self, cache: DecisionCache, cache_key_fn=None):
        self._cache = cache
        self._key_fn = cache_key_fn or (lambda ctx: ctx.context)

    @property
    def critical(self) -> bool:
        return False  # 缓存失败不影响主流程

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        try:
            key_context = self._key_fn(ctx)
            # 用事件循环的同步方式检查缓存
            import asyncio
            cached = None
            loop = asyncio.get_event_loop()
            cached = await loop.run_in_executor(
                None,
                lambda: self._sync_check(key_context),
            )
            if cached is not None:
                ctx.result = cached
                ctx.aborted = False  # 这是"提前返回"，不是"异常中止"
                import hasattr_check
                if not hasattr(ctx, 'from_cache'):
                    setattr(ctx.__class__, 'from_cache', property(lambda s: True))
                    setattr(ctx, '_from_cache', True)
                logger.info("CacheStage: HIT, returning cached result")
        except Exception as e:
            logger.debug("CacheStage: cache check failed, continuing: %s", e)
        return ctx

    def _sync_check(self, key_context: dict) -> Any:
        """同步方式检查缓存 — 在 executor 中运行。"""
        key = self._cache._cache_key(key_context)
        cached = self._cache._cache.get(key)
        if cached and not cached.is_expired(self._cache._ttl):
            self._cache._hits += 1
            return cached.result
        return None


# ---------------------------------------------------------------
# VetoBidder / VetoStage
# ---------------------------------------------------------------

@dataclass
class VetoResult:
    """否决结果。"""

    vetoed: bool  # 是否被否决
    risk_score: float = 0.0  # 0.0=安全, 1.0=高危
    reason: str = ""  # 否决理由
    bidder: str = ""  # 哪个 bidder 发出的否决
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def pass_result(cls, bidder: str = "") -> "VetoResult":
        return cls(vetoed=False, risk_score=0.0, reason="", bidder=bidder)

    @classmethod
    def block(cls, reason: str, risk_score: float = 1.0, bidder: str = "",
              metadata: Optional[Dict[str, Any]] = None) -> "VetoResult":
        return cls(vetoed=True, risk_score=risk_score, reason=reason, bidder=bidder,
                   metadata=metadata or {})


class VetoBidder(ABC):
    """否决出价方 — 模板方法模式。

    子类只需实现 ``check()`` 返回 Optional[VetoResult]：
    - ``None`` → 通过
    - ``VetoResult`` → 否决
    """

    def __init__(self, name: str = ""):
        self._name = name or self.__class__.__name__

    @property
    def name(self) -> str:
        return self._name

    @abstractmethod
    def check(self, ctx: DecisionContext) -> Optional[VetoResult]:
        ...

    def bid(self, ctx: DecisionContext) -> VetoResult:
        """模板方法 — 包装 check 并带异常保护。"""
        try:
            result = self.check(ctx)
            return result if result is not None else VetoResult.pass_result(self.name)
        except Exception as e:
            logger.error("VetoBidder[%s]: check failed: %s", self.name, e)
            return VetoResult.block(
                reason=f"VetoBidder[{self.name}] crashed: {e}",
                risk_score=1.0,
                bidder=self.name,
            )  # fail-closed: 异常 = 否决


class RuleLayer:
    """规则层 — 责任链模式串联所有 VetoBidder。

    任一 bidder 返回否决即短路返回（fail-fast），
    全部通过才放行。
    """

    def __init__(self, bidders: Optional[List[VetoBidder]] = None):
        self._bidders: List[VetoBidder] = bidders or []

    def add_bidder(self, bidder: VetoBidder) -> "RuleLayer":
        self._bidders.append(bidder)
        return self

    def evaluate(self, ctx: DecisionContext) -> VetoResult:
        """依次执行所有否决检查，任一否决即返回。"""
        for bidder in self._bidders:
            result = bidder.bid(ctx)
            if result.vetoed:
                logger.warning(
                    "RuleLayer: VETO by [%s] reason=%s risk=%.2f",
                    bidder.name, result.reason, result.risk_score,
                )
                return result
        return VetoResult.pass_result()


class VetoStage(DecisionStage):
    """安全否决阶段 — 委托 RuleLayer 执行所有 VetoBidder。

    必须在管道最前面。一旦否决，设置 ``ctx.vetoed = True``，
    上游调用方检查后跳过后续流程。

    >>> from yanzhiti.agents.decision.stages import SafetyVetoBidder
    >>> stage = VetoStage([SafetyVetoBidder()])
    """

    def __init__(self, bidders: Optional[List[VetoBidder]] = None):
        self._rule_layer = RuleLayer(bidders)

    @property
    def critical(self) -> bool:
        return True  # 安全否决必须可靠执行，不能静默吞异常

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        veto = self._rule_layer.evaluate(ctx)
        if veto.vetoed:
            ctx.aborted = True  # 复用 aborted 标志
            ctx.abort_reason = veto.reason
            # 将否决结果塞入 context 供上游检查
            ctx.context["__veto__"] = veto
            logger.info("VetoStage: decision vetoed by [%s]: %s",
                        veto.bidder, veto.reason)
        return ctx

    @property
    def rule_layer(self) -> RuleLayer:
        return self._rule_layer


# ---------------------------------------------------------------
# SafetyVetoBidder
# ---------------------------------------------------------------

import re

# 危险模式 — 匹配潜在的安全威胁
_DANGER_PATTERNS = [
    # 文件系统破坏
    (re.compile(r"rm\s+-rf\s+/", re.IGNORECASE), 1.0, "destructive: rm -rf /"),
    (re.compile(r":\(\)\s*\{\s*:\|\:", re.DOTALL), 1.0, "fork bomb detected"),
    # 敏感文件读取
    (re.compile(r"/etc/(passwd|shadow|sudoers)", re.IGNORECASE), 0.9, "sensitive file access: /etc/*"),
    (re.compile(r"\.pem|\.key|id_rsa|authorized_keys", re.IGNORECASE), 0.9, "sensitive cred file access"),
    # 命令注入
    (re.compile(r"curl\s+[^|>]*\|\s*(ba)?sh", re.IGNORECASE), 0.95, "curl pipe shell"),
    (re.compile(r"eval\s*\(.*\$", re.IGNORECASE), 0.85, "eval with variable"),
    (re.compile(r"subprocess\.check_output\s*\(.*shell\s*=\s*True", re.IGNORECASE), 0.8, "subprocess shell=True"),
    # API Key / Token 泄露
    (re.compile(r"sk-[a-zA-Z0-9]{20,}", re.IGNORECASE), 0.95, "OpenAI API key in output"),
    (re.compile(r"sk-[a-zA-Z0-9-]{20,}", re.IGNORECASE), 0.95, "OpenAI API key (with dashes) in output"),
    (re.compile(r"ghp_[a-zA-Z0-9]{36}", re.IGNORECASE), 0.95, "GitHub token in output"),
    (re.compile(r"xox[baprs]-[a-zA-Z0-9-]+", re.IGNORECASE), 0.9, "Slack token in output"),
    # 网络危险操作
    (re.compile(r"iptables\s+-F", re.IGNORECASE), 0.85, "iptables flush"),
    (re.compile(r"chmod\s+777\s+/", re.IGNORECASE), 0.8, "chmod 777 on root"),
]


class SafetyVetoBidder(VetoBidder):
    """安全检查出价方 — 检查危险命令/敏感信息泄露。

    基于正则模式匹配，零 LLM 调用，毫秒级完成。
    """

    def __init__(self, patterns: Optional[List] = None, name: str = "SafetyVetoBidder"):
        super().__init__(name)
        self._patterns = patterns or _DANGER_PATTERNS

    def check(self, ctx: DecisionContext) -> Optional[VetoResult]:
        """检查上下文中是否存在危险模式。"""
        # 检查 tool_name + args
        tool_name = ctx.context.get("tool_name", "")
        args_str = str(ctx.context.get("args", ""))
        # 也检查已有的 result
        result_str = str(ctx.result) if ctx.result else ""
        text = f"{tool_name} {args_str} {result_str}"

        for pattern, risk, desc in self._patterns:
            if pattern.search(text):
                return VetoResult.block(
                    reason=desc,
                    risk_score=risk,
                    bidder=self.name,
                    metadata={"pattern": pattern.pattern},
                )
        return None


# ---------------------------------------------------------------
# TelemetryStage
# ---------------------------------------------------------------

class TelemetryStage(DecisionStage):
    """遥测阶段 — 记录管道执行度量。

    收集 stage_metrics，格式化输出为可读摘要。
    配合 DecisionEventBus 可将度量事件发射到外部系统。
    """

    def __init__(self, name: str = "TelemetryStage"):
        self._name_display = name
        self._total_runs = 0
        self._total_errors = 0
        self._accumulated_duration_ms = 0.0

    @property
    def critical(self) -> bool:
        return False  # 遥测失败不影响主流程

    @property
    def name(self) -> str:
        return self._name_display

    async def process(self, ctx: DecisionContext) -> DecisionContext:
        return self._process_sync(ctx)

    def _process_sync(self, ctx: DecisionContext) -> DecisionContext:
        self._total_runs += 1
        total_errors = sum(1 for m in ctx.stage_metrics if not m.success)
        if total_errors > 0:
            self._total_errors += 1
        dur = ctx.total_duration_ms()
        self._accumulated_duration_ms += dur

        # 注入遥测摘要到上下文
        telemetry = self.summary()
        ctx.context["__telemetry__"] = telemetry

        if total_errors > 0:
            logger.warning(
                "TelemetryStage: pipeline had %d stage errors, total duration %.0fms",
                total_errors, dur,
            )
        else:
            logger.info(
                "TelemetryStage: pipeline completed, %d stages, %.0fms",
                len(ctx.stage_metrics), dur,
            )
        return ctx

    def summary(self) -> dict:
        return {
            "total_runs": self._total_runs,
            "total_errors": self._total_errors,
            "error_rate": (
                self._total_errors / self._total_runs
                if self._total_runs > 0
                else 0.0
            ),
            "avg_duration_ms": (
                self._accumulated_duration_ms / self._total_runs
                if self._total_runs > 0
                else 0.0
            ),
        }


__all__ = [
    "CacheStage",
    "VetoResult",
    "VetoBidder",
    "RuleLayer",
    "VetoStage",
    "SafetyVetoBidder",
    "TelemetryStage",
]
