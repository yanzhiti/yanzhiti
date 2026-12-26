# -*- coding: utf-8 -*-
"""Grey decision engine.

Evaluates uncertainty and produces three-value decisions.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional, Dict, Any

from .types import (
    DecisionValue, DecisionContext, DecisionResult,
    GreyReason, ProcessingStrategy, UncertaintySignal,
)

logger = logging.getLogger(__name__)


class GreyDecisionEngine:
    """Engine for evaluating three-value decisions.

    不确定度 = w_conf * (1 - confidence)
              + w_risk * risk_score
              + w_info * (1 - info_completeness)
              + w_val * value_conflict_score

    映射：
    - < no_threshold -> YES (低不确定度，确信)
    - > yes_threshold -> NO  (高不确定度，拒绝)
    - 中间 -> GREY (需进一步处理)

    GREY 决策会根据主导原因推荐处理策略。
    """

    def __init__(
        self,
        default_yes_threshold: float = 0.6,
        default_no_threshold: float = 0.2,
    ):
        self.default_yes_threshold = default_yes_threshold
        self.default_no_threshold = default_no_threshold
        self._lock = threading.RLock()

        # Statistics
        self._stats = {
            "total_decisions": 0,
            "yes_decisions": 0,
            "no_decisions": 0,
            "grey_decisions": 0,
        }

    def evaluate(self, context: DecisionContext) -> DecisionResult:
        """Evaluate a three-value decision from context."""
        with self._lock:
            self._stats["total_decisions"] += 1

            # Hard constraints always result in NO
            if context.hard_constraints_violated or context.ethics_red_line:
                self._stats["no_decisions"] += 1
                return DecisionResult(
                    decision_value=DecisionValue.NO,
                    uncertainty_score=0.0,
                    reason="Hard constraint or ethics red line violated",
                    signals=self._extract_signals(context),
                )

            # Calculate uncertainty score
            uncertainty = self._calculate_uncertainty(context)

            # Determine thresholds
            yes_threshold = context.yes_threshold or self.default_yes_threshold
            no_threshold = context.no_threshold or self.default_no_threshold

            # Map uncertainty to decision value
            if uncertainty < no_threshold:
                decision_value = DecisionValue.YES
                self._stats["yes_decisions"] += 1
                reason = (
                    f"Low uncertainty ({uncertainty:.2f}) below YES "
                    f"threshold ({no_threshold})"
                )
            elif uncertainty > yes_threshold:
                decision_value = DecisionValue.NO
                self._stats["no_decisions"] += 1
                reason = (
                    f"High uncertainty ({uncertainty:.2f}) above NO "
                    f"threshold ({yes_threshold})"
                )
            else:
                decision_value = DecisionValue.GREY
                self._stats["grey_decisions"] += 1
                grey_reason = self._identify_grey_reason(context)
                reason = (
                    f"Grey decision ({uncertainty:.2f}): {grey_reason.value}"
                )

            result = DecisionResult(
                decision_value=decision_value,
                uncertainty_score=uncertainty,
                reason=reason,
                signals=self._extract_signals(context),
            )

            # For grey decisions, recommend a strategy
            if decision_value == DecisionValue.GREY:
                grey_reason = self._identify_grey_reason(context)
                result.grey_reason = grey_reason
                result.recommended_strategy = self._recommend_strategy(grey_reason)

            return result

    def _calculate_uncertainty(self, context: DecisionContext) -> float:
        """Calculate uncertainty score from context."""
        weights = context.weights

        components = {
            "confidence": weights.get("confidence", 0.4) * (1.0 - context.confidence),
            "risk": weights.get("risk", 0.3) * context.risk_score,
            "info_completeness": weights.get("info_completeness", 0.2) * (
                1.0 - context.info_completeness
            ),
            "value_conflict": weights.get("value_conflict", 0.1)
            * context.value_conflict_score,
        }

        # Add additional signals
        for signal in context.signals:
            if signal.name in components:
                # Weighted average with existing component
                existing_weight = weights.get(signal.name, 0.1)
                existing_value = (
                    components.get(signal.name, 0.0) / max(existing_weight, 0.001)
                )
                merged = (
                    existing_value * existing_weight
                    + signal.value * signal.weight
                ) / (existing_weight + signal.weight)
                components[signal.name] = merged * (existing_weight + signal.weight)
            else:
                components[signal.name] = signal.value * signal.weight

        total = sum(components.values())

        # Clamp to [0, 1]
        return max(0.0, min(1.0, total))

    def _identify_grey_reason(self, context: DecisionContext) -> GreyReason:
        """Identify the dominant reason for grey status."""
        if context.info_completeness < 0.5:
            return GreyReason.INSUFFICIENT_INFO
        if context.value_conflict_score > 0.5:
            return GreyReason.MULTI_OBJECTIVE_CONFLICT
        if abs(context.confidence - 0.5) < 0.1:
            return GreyReason.PROBABILITY_BOUNDARY
        if context.risk_score > 0.5:
            return GreyReason.PROBABILITY_BOUNDARY

        # Check signals
        for signal in context.signals:
            if signal.name == "prediction_error" and signal.value > 0.5:
                return GreyReason.CONTRADICTORY_EVIDENCE
            if signal.name == "novelty" and signal.value > 0.7:
                return GreyReason.NOVEL_SITUATION

        return GreyReason.VALUE_AMBIGUITY

    def _recommend_strategy(self, reason: Optional[GreyReason]) -> ProcessingStrategy:
        """Recommend a processing strategy based on grey reason."""
        if reason is None:
            return ProcessingStrategy.INFORMATION_ENHANCEMENT

        mapping = {
            GreyReason.INSUFFICIENT_INFO: ProcessingStrategy.INFORMATION_ENHANCEMENT,
            GreyReason.MULTI_OBJECTIVE_CONFLICT: ProcessingStrategy.SCENARIO_SIMULATION,
            GreyReason.PROBABILITY_BOUNDARY: ProcessingStrategy.ELASTIC_EXECUTION,
            GreyReason.VALUE_AMBIGUITY: ProcessingStrategy.SCENARIO_SIMULATION,
            GreyReason.NOVEL_SITUATION: ProcessingStrategy.INFORMATION_ENHANCEMENT,
            GreyReason.CONTRADICTORY_EVIDENCE: ProcessingStrategy.SCENARIO_SIMULATION,
        }
        return mapping.get(reason, ProcessingStrategy.INFORMATION_ENHANCEMENT)

    def _extract_signals(self, context: DecisionContext) -> list:
        """Extract all signals from context."""
        signals = [
            UncertaintySignal(
                name="confidence",
                value=1.0 - context.confidence,
                weight=context.weights.get("confidence", 0.4),
                source="context",
            ),
            UncertaintySignal(
                name="risk",
                value=context.risk_score,
                weight=context.weights.get("risk", 0.3),
                source="context",
            ),
            UncertaintySignal(
                name="info_completeness",
                value=1.0 - context.info_completeness,
                weight=context.weights.get("info_completeness", 0.2),
                source="context",
            ),
            UncertaintySignal(
                name="value_conflict",
                value=context.value_conflict_score,
                weight=context.weights.get("value_conflict", 0.1),
                source="context",
            ),
        ]
        signals.extend(context.signals)
        return signals

    def get_stats(self) -> Dict[str, Any]:
        """Get engine statistics."""
        with self._lock:
            stats = dict(self._stats)
            total = stats["total_decisions"]
            if total > 0:
                stats["yes_rate"] = stats["yes_decisions"] / total
                stats["no_rate"] = stats["no_decisions"] / total
                stats["grey_rate"] = stats["grey_decisions"] / total
            return stats

    def reset_stats(self):
        """Reset statistics."""
        with self._lock:
            self._stats = {
                "total_decisions": 0,
                "yes_decisions": 0,
                "no_decisions": 0,
                "grey_decisions": 0,
            }


# Singleton
_engine_instance: Optional[GreyDecisionEngine] = None
_engine_lock = threading.Lock()


def get_grey_decision_engine() -> GreyDecisionEngine:
    """Get or create the global grey decision engine."""
    global _engine_instance
    with _engine_lock:
        if _engine_instance is None:
            _engine_instance = GreyDecisionEngine()
        return _engine_instance


def reset_grey_decision_engine():
    """Reset the global engine (for testing)."""
    global _engine_instance
    with _engine_lock:
        _engine_instance = None
