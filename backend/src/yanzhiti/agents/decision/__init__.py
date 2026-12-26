# -*- coding: utf-8 -*-
"""决策基础设施 — 可组合的决策管道、缓存、事件总线、安全否决。

移植自 xingzierai-evoplatform 的 DecisionBus v3，零外部依赖。
"""

from .pipeline import (
    CircuitBreaker,
    DecisionContext,
    DecisionPipeline,
    DecisionStage,
    StageMetric,
)
from .cache import CachedDecision, DecisionCache
from .events import DecisionEvent, DecisionEventBus
from .stages import (
    CacheStage,
    VetoResult,
    VetoBidder,
    RuleLayer,
    VetoStage,
    SafetyVetoBidder,
    TelemetryStage,
)

__all__ = [
    # pipeline
    "StageMetric",
    "DecisionContext",
    "DecisionStage",
    "CircuitBreaker",
    "DecisionPipeline",
    # cache
    "CachedDecision",
    "DecisionCache",
    # events
    "DecisionEvent",
    "DecisionEventBus",
    # stages
    "CacheStage",
    "VetoResult",
    "VetoBidder",
    "RuleLayer",
    "VetoStage",
    "SafetyVetoBidder",
    "TelemetryStage",
]
