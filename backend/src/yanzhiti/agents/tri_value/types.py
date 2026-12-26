# -*- coding: utf-8 -*-
"""Type definitions for the three-value decision framework.

三值决策(YES/NO/GREY)框架的类型定义。基于《论智能体的演进》理论：
- YES:  确信的肯定决策
- NO:   确信的否定决策（含硬约束/伦理红线违规)
- GREY: 不确定，需要进一步处理
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, Any, List


class DecisionValue(str, Enum):
    """Three-value decision outcomes."""

    YES = "yes"
    NO = "no"
    GREY = "grey"

    @property
    def is_binary(self) -> bool:
        """Return True if this is a binary (definite) decision."""
        return self in (DecisionValue.YES, DecisionValue.NO)

    @property
    def is_grey(self) -> bool:
        """Return True if this is a grey (uncertain) decision."""
        return self == DecisionValue.GREY


class GreyReason(str, Enum):
    """Reasons why a decision is in the grey zone."""

    INSUFFICIENT_INFO = "insufficient_info"      # 信息不全
    MULTI_OBJECTIVE_CONFLICT = "multi_objective_conflict"  # 多目标冲突
    PROBABILITY_BOUNDARY = "probability_boundary"  # 概率临界
    VALUE_AMBIGUITY = "value_ambiguity"          # 价值模糊
    NOVEL_SITUATION = "novel_situation"          # 新颖情况
    CONTRADICTORY_EVIDENCE = "contradictory_evidence"  # 矛盾证据


class ProcessingStrategy(str, Enum):
    """Strategies for processing grey decisions."""

    INFORMATION_ENHANCEMENT = "information_enhancement"  # 信息增强
    SCENARIO_SIMULATION = "scenario_simulation"          # 情景模拟
    ELASTIC_EXECUTION = "elastic_execution"              # 弹性执行
    HUMAN_FALLBACK = "human_fallback"                    # 人工兜底


class Resolution(str, Enum):
    """How a grey decision was resolved."""

    TO_YES = "to_yes"        # Resolved to YES
    TO_NO = "to_no"          # Resolved to NO
    TIMEOUT = "timeout"      # Timed out
    HUMAN = "human"          # Human decided
    STILL_GREY = "still_grey"  # Still grey (failed to resolve)
    CANCELLED = "cancelled"  # Cancelled


@dataclass
class UncertaintySignal:
    """A single signal contributing to uncertainty."""

    name: str
    value: float  # 0.0 (no uncertainty) to 1.0 (max uncertainty)
    weight: float = 1.0
    source: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class DecisionContext:
    """Context for making a three-value decision.

    Provides all the signals needed to evaluate uncertainty.
    """

    # Core signals
    confidence: float = 1.0           # 0.0 to 1.0
    risk_score: float = 0.0           # 0.0 to 1.0
    info_completeness: float = 1.0    # 0.0 to 1.0
    value_conflict_score: float = 0.0  # 0.0 to 1.0

    # Additional signals
    signals: List[UncertaintySignal] = field(default_factory=list)

    # Constraints
    hard_constraints_violated: bool = False
    ethics_red_line: bool = False

    # Context info
    description: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    # Weights for uncertainty calculation
    weights: Dict[str, float] = field(default_factory=lambda: {
        "confidence": 0.4,
        "risk": 0.3,
        "info_completeness": 0.2,
        "value_conflict": 0.1,
    })

    # Thresholds for decision mapping
    # 0.0 = sentinel meaning "use engine default"
    yes_threshold: float = 0.0
    no_threshold: float = 0.0


@dataclass
class DecisionResult:
    """The result of a three-value decision evaluation."""

    decision_value: DecisionValue
    uncertainty_score: float  # 0.0 to 1.0
    reason: str
    recommended_strategy: Optional[ProcessingStrategy] = None
    grey_reason: Optional[GreyReason] = None
    signals: List[UncertaintySignal] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)

    # Resolution (filled in when grey is resolved)
    resolved_value: Optional[DecisionValue] = None
    resolution: Optional[Resolution] = None
    resolved_at: Optional[float] = None
    resolution_metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_resolved(self) -> bool:
        """Return True if a grey decision has been resolved."""
        return self.resolved_value is not None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for storage."""
        return {
            "decision_value": self.decision_value.value,
            "uncertainty_score": self.uncertainty_score,
            "reason": self.reason,
            "recommended_strategy": (
                self.recommended_strategy.value if self.recommended_strategy else None
            ),
            "grey_reason": self.grey_reason.value if self.grey_reason else None,
            "resolved_value": self.resolved_value.value if self.resolved_value else None,
            "resolution": self.resolution.value if self.resolution else None,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
            "metadata": self.metadata,
            "resolution_metadata": self.resolution_metadata,
        }
