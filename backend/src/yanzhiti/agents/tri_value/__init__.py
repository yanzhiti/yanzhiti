# -*- coding: utf-8 -*-
"""Three-value decision (Grey Decision) framework.

Provides a principled way to handle uncertainty for autonomous agents:
- YES  : confident affirmative decision
- NO   : confident negative decision (hard constraint / ethics violation)
- GREY : uncertain, requires further processing

Key components:
- types:        data types (DecisionValue, DecisionContext, DecisionResult, ...)
- engine:       GreyDecisionEngine for uncertainty evaluation
- resolver:     GreyStateTracker for resolving grey decisions
- strategies:   processing strategies (info enhancement / simulation / elastic)
- checkpoint:   tool-call checkpoint using the grey engine

Example:
    >>> from yanzhiti.agents.tri_value import GreyDecisionEngine, DecisionContext, DecisionValue
    >>> engine = GreyDecisionEngine()
    >>> ctx = DecisionContext(confidence=0.3, risk_score=0.7)
    >>> result = engine.evaluate(ctx)
    >>> result.decision_value in (DecisionValue.YES, DecisionValue.NO, DecisionValue.GREY)
    True
"""
from .types import (
    DecisionValue, GreyReason, ProcessingStrategy, Resolution,
    UncertaintySignal, DecisionContext, DecisionResult,
)
from .engine import (
    GreyDecisionEngine, get_grey_decision_engine, reset_grey_decision_engine,
)
from .resolver import GreyStateTracker, GreyResolution
from .strategies import (
    GreyProcessingStrategy, InformationEnhancement, ScenarioSimulation,
    ElasticExecution, select_strategy_for_reason,
)
from .checkpoint import (
    pre_observe, post_observe, create_checkpoint,
)

__all__ = [
    # types
    "DecisionValue", "GreyReason", "ProcessingStrategy", "Resolution",
    "UncertaintySignal", "DecisionContext", "DecisionResult",
    # engine
    "GreyDecisionEngine", "get_grey_decision_engine",
    "reset_grey_decision_engine",
    # resolver
    "GreyStateTracker", "GreyResolution",
    # strategies
    "GreyProcessingStrategy", "InformationEnhancement", "ScenarioSimulation",
    "ElasticExecution", "select_strategy_for_reason",
    # checkpoint
    "pre_observe", "post_observe", "create_checkpoint",
]
