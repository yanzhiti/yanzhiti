# -*- coding: utf-8 -*-
"""Grey decision processing strategies.

Three main strategies for handling grey decisions:
1. InformationEnhancement: gather more data to push grey -> yes/no
2. ScenarioSimulation: simulate in sandbox
3. ElasticExecution: take reversible trial actions
"""
from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any

from .types import (
    DecisionContext, DecisionResult, DecisionValue,
    GreyReason, ProcessingStrategy, Resolution,
)

logger = logging.getLogger(__name__)


class GreyProcessingStrategy(ABC):
    """Abstract base class for grey decision processing strategies."""

    @property
    @abstractmethod
    def strategy_type(self) -> ProcessingStrategy:
        """Return the strategy type."""
        pass

    @abstractmethod
    def process(
        self,
        context: DecisionContext,
        result: DecisionResult,
    ) -> Optional[DecisionResult]:
        """Process a grey decision.

        Returns:
            Updated DecisionResult with resolution, or None if still grey
        """
        pass

    def _resolve(
        self,
        result: DecisionResult,
        new_value: DecisionValue,
        resolution: Resolution,
        reason: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> DecisionResult:
        """Helper to resolve a decision."""
        result.resolved_value = new_value
        result.resolution = resolution
        result.resolved_at = time.time()
        result.reason = f"{result.reason} -> {new_value.value}: {reason}"
        if metadata:
            result.resolution_metadata.update(metadata)
        return result


class InformationEnhancement(GreyProcessingStrategy):
    """Strategy: gather more information to resolve grey decisions.

    Best for: INSUFFICIENT_INFO, NOVEL_SITUATION
    """

    @property
    def strategy_type(self) -> ProcessingStrategy:
        return ProcessingStrategy.INFORMATION_ENHANCEMENT

    def process(
        self,
        context: DecisionContext,
        result: DecisionResult,
    ) -> Optional[DecisionResult]:
        """Try to enhance information and re-evaluate."""
        logger.info(
            f"InformationEnhancement: gathering more data "
            f"(uncertainty={result.uncertainty_score:.2f})"
        )
        # Stub: full implementation queries memory / asks clarifying questions.
        return None


class ScenarioSimulation(GreyProcessingStrategy):
    """Strategy: simulate scenarios to evaluate options.

    Best for: MULTI_OBJECTIVE_CONFLICT, VALUE_AMBIGUITY, CONTRADICTORY_EVIDENCE
    """

    @property
    def strategy_type(self) -> ProcessingStrategy:
        return ProcessingStrategy.SCENARIO_SIMULATION

    def process(
        self,
        context: DecisionContext,
        result: DecisionResult,
    ) -> Optional[DecisionResult]:
        """Run scenario simulations."""
        logger.info(
            f"ScenarioSimulation: simulating options "
            f"(uncertainty={result.uncertainty_score:.2f})"
        )
        # Stub: full implementation simulates candidate actions in sandbox.
        return None


class ElasticExecution(GreyProcessingStrategy):
    """Strategy: execute reversible trial actions.

    Best for: PROBABILITY_BOUNDARY
    """

    @property
    def strategy_type(self) -> ProcessingStrategy:
        return ProcessingStrategy.ELASTIC_EXECUTION

    def process(
        self,
        context: DecisionContext,
        result: DecisionResult,
    ) -> Optional[DecisionResult]:
        """Execute elastic trial."""
        logger.info(
            f"ElasticExecution: executing trial "
            f"(uncertainty={result.uncertainty_score:.2f})"
        )
        # Stub: full implementation executes low-risk reversible action.
        return None


# Strategy registry
_STRATEGIES = {
    ProcessingStrategy.INFORMATION_ENHANCEMENT: InformationEnhancement,
    ProcessingStrategy.SCENARIO_SIMULATION: ScenarioSimulation,
    ProcessingStrategy.ELASTIC_EXECUTION: ElasticExecution,
}


def select_strategy_for_reason(reason: GreyReason) -> GreyProcessingStrategy:
    """Select the best strategy for a given grey reason."""
    mapping = {
        GreyReason.INSUFFICIENT_INFO: ProcessingStrategy.INFORMATION_ENHANCEMENT,
        GreyReason.MULTI_OBJECTIVE_CONFLICT: ProcessingStrategy.SCENARIO_SIMULATION,
        GreyReason.PROBABILITY_BOUNDARY: ProcessingStrategy.ELASTIC_EXECUTION,
        GreyReason.VALUE_AMBIGUITY: ProcessingStrategy.SCENARIO_SIMULATION,
        GreyReason.NOVEL_SITUATION: ProcessingStrategy.INFORMATION_ENHANCEMENT,
        GreyReason.CONTRADICTORY_EVIDENCE: ProcessingStrategy.SCENARIO_SIMULATION,
    }
    strategy_type = mapping.get(reason, ProcessingStrategy.INFORMATION_ENHANCEMENT)
    return _STRATEGIES[strategy_type]()
