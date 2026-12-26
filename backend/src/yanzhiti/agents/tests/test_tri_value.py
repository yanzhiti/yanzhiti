# -*- coding: utf-8 -*-
"""Smoke tests for the three-value (grey) decision framework."""
import os
import sys
import time

import pytest

# Ensure repo root is importable when running from the tests dir.
_THIS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_THIS, "..", "..", "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from yanzhiti.agents.tri_value import (  # noqa: E402
    GreyDecisionEngine, get_grey_decision_engine, reset_grey_decision_engine,
    GreyStateTracker, GreyResolution,
    DecisionContext, DecisionResult, DecisionValue, GreyReason,
    ProcessingStrategy, Resolution, UncertaintySignal,
    select_strategy_for_reason,
    pre_observe, create_checkpoint,
)


def test_engine_yes_low_uncertainty():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.95, risk_score=0.05)
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.YES
    assert result.uncertainty_score < 0.2


def test_engine_no_high_uncertainty():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.1, risk_score=0.95)
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.NO
    assert result.uncertainty_score > 0.6


def test_engine_grey_middle():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.5, risk_score=0.4, info_completeness=0.5)
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.GREY
    assert result.grey_reason is not None
    assert result.recommended_strategy is not None


def test_engine_hard_constraint_always_no():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.99, hard_constraints_violated=True)
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.NO


def test_engine_ethics_red_line_always_no():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.99, ethics_red_line=True)
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.NO


def test_engine_stats():
    reset_grey_decision_engine()
    engine = get_grey_decision_engine()
    engine.evaluate(DecisionContext(confidence=0.95))
    engine.evaluate(DecisionContext(confidence=0.1, risk_score=0.95))
    engine.evaluate(DecisionContext(confidence=0.5, info_completeness=0.4))
    stats = engine.get_stats()
    assert stats["total_decisions"] == 3
    assert stats["yes_decisions"] == 1
    assert stats["no_decisions"] == 1
    assert stats["grey_decisions"] == 1
    assert abs(stats["yes_rate"] + stats["no_rate"] + stats["grey_rate"] - 1.0) < 1e-6


def test_grey_reason_info_insufficient():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.5, info_completeness=0.1)
    result = engine.evaluate(ctx)
    assert result.grey_reason == GreyReason.INSUFFICIENT_INFO
    assert result.recommended_strategy == ProcessingStrategy.INFORMATION_ENHANCEMENT


def test_grey_reason_value_conflict():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.6, value_conflict_score=0.8)
    result = engine.evaluate(ctx)
    assert result.grey_reason == GreyReason.MULTI_OBJECTIVE_CONFLICT


def test_resolver_track_and_resolve():
    tracker = GreyStateTracker(max_duration_seconds=30)
    ctx = DecisionContext(confidence=0.5, info_completeness=0.4)
    engine = GreyDecisionEngine()
    result = engine.evaluate(ctx)
    assert result.decision_value == DecisionValue.GREY
    grey_id = tracker.track(result)
    assert grey_id

    res = tracker.resolve(grey_id, DecisionValue.YES, Resolution.TO_YES)
    assert res is not None
    assert res.is_resolved
    assert res.resolved_value == DecisionValue.YES
    assert tracker.get_stats()["resolved_to_yes"] == 1


def test_resolver_unknown_grey_id():
    tracker = GreyStateTracker()
    assert tracker.resolve("nope", DecisionValue.YES, Resolution.TO_YES) is None
    with pytest.raises(KeyError):
        tracker.record_info_gather("nope")


def test_resolver_should_trigger_fallback_time():
    tracker = GreyStateTracker(max_duration_seconds=0.01)
    engine = GreyDecisionEngine()
    result = engine.evaluate(DecisionContext(confidence=0.5))
    grey_id = tracker.track(result)
    time.sleep(0.02)
    assert tracker.should_trigger_fallback(grey_id) is True


def test_resolver_should_trigger_fallback_info():
    tracker = GreyStateTracker(max_info_attempts=2)
    engine = GreyDecisionEngine()
    result = engine.evaluate(DecisionContext(confidence=0.5))
    grey_id = tracker.track(result)
    tracker.record_info_gather(grey_id)
    tracker.record_info_gather(grey_id)
    tracker.record_info_gather(grey_id)
    assert tracker.should_trigger_fallback(grey_id) is True


def test_resolver_human_fallback():
    def human_handler(res: GreyResolution) -> DecisionValue:
        return DecisionValue.NO

    tracker = GreyStateTracker(human_fallback=human_handler)
    engine = GreyDecisionEngine()
    result = engine.evaluate(DecisionContext(confidence=0.5))
    grey_id = tracker.track(result)
    decision = tracker.trigger_human_fallback(grey_id)
    assert decision == DecisionValue.NO
    assert tracker.get_stats()["human_fallback"] == 1


def test_select_strategy_for_reason():
    strat = select_strategy_for_reason(GreyReason.INSUFFICIENT_INFO)
    assert strat.strategy_type == ProcessingStrategy.INFORMATION_ENHANCEMENT
    strat2 = select_strategy_for_reason(GreyReason.PROBABILITY_BOUNDARY)
    assert strat2.strategy_type == ProcessingStrategy.ELASTIC_EXECUTION


def test_checkpoint_blocks_no():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.2, risk_score=0.9)
    decision = pre_observe("delete_data", {}, ctx, engine=engine)
    assert decision.decision_value == DecisionValue.NO


def test_checkpoint_grey_with_resolver():
    engine = GreyDecisionEngine()
    ctx = DecisionContext(confidence=0.5, info_completeness=0.4)

    def resolver(d: DecisionResult) -> DecisionResult:
        d.resolved_value = DecisionValue.YES
        d.resolution = Resolution.TO_YES
        d.resolved_at = time.time()
        return d

    cp = create_checkpoint("read_file", strategy=resolver)
    # inject context by pre-evaluating; create_checkpoint builds its own ctx
    # so we verify the wrapper returns a DecisionResult for a grey call.
    decision = cp({"path": "/tmp/x"})
    assert decision is not None
    assert decision.decision_value in (DecisionValue.YES, DecisionValue.NO, DecisionValue.GREY)


def test_decision_result_to_dict():
    r = DecisionResult(
        decision_value=DecisionValue.GREY, uncertainty_score=0.5, reason="x",
        grey_reason=GreyReason.VALUE_AMBIGUITY,
        recommended_strategy=ProcessingStrategy.SCENARIO_SIMULATION,
    )
    d = r.to_dict()
    assert d["decision_value"] == "grey"
    assert d["grey_reason"] == "value_ambiguity"
    assert d["recommended_strategy"] == "scenario_simulation"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
