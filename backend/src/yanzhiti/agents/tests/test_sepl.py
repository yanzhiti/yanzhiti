# -*- coding: utf-8 -*-
"""Smoke tests for SEPL (Self-Evolution Protocol Layer)."""
import os
import sys

import pytest

_THIS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_THIS, "..", "..", "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from yanzhiti.agents.sepl import (  # noqa: E402
    SEPLEvolutionLoop, EvolutionResult,
    ReflectOperator, SelectOperator, ImproveOperator,
    EvaluateOperator, CommitOperator, RollbackOperator,
    EvolutionOperator,
)
from yanzhiti.agents.rspl import VersionManager, ResourceCollection  # noqa: E402


def test_reflect_validate_requires_error():
    op = ReflectOperator()
    assert op.validate(failure_context={"error": "x"})
    assert op.validate(failure_context={"failure_reason": "y"})
    assert not op.validate(failure_context={"foo": "bar"})


def test_reflect_execute_without_llm():
    op = ReflectOperator()
    analysis = op.execute(failure_context={"error": "boom", "resource_name": "p1"})
    assert analysis["hypothesis"]
    assert len(op.traces) == 1
    assert op.traces[0].operator == EvolutionOperator.REFLECT


def test_select_scores_and_filters():
    op = SelectOperator()
    candidates = [
        {"name": "p1", "evolvable": True, "failure_count": 1},
        {"name": "p2", "evolvable": False, "failure_count": 0},
    ]
    analysis = {"target_resources": ["p1"]}
    selected = op.execute(candidates=candidates, analysis=analysis)
    assert selected == ["p1"]  # p1 score 1.0, p2 score 0.0
    assert op.validate(candidates=candidates)


def test_select_empty_invalid():
    op = SelectOperator()
    assert not op.validate(candidates=[])


def test_improve_with_optimizer():
    class FakeOptimizer:
        def optimize(self, resource, plan):
            return {"improved": resource}

    op = ImproveOperator(optimizer=FakeOptimizer())
    out = op.execute(resource={"name": "p1"}, improvement_plan={"hypothesis": "x"})
    assert out == {"improved": {"name": "p1"}}
    assert op.validate(resource={"name": "p1"}, improvement_plan={"a": 1})
    assert not op.validate(resource={"name": "p1"}, improvement_plan={})


def test_evaluate_with_evaluator():
    class FakeEvaluator:
        def evaluate(self, candidate, validation_set):
            return {"accuracy": 0.9, "confidence": 0.8}

    op = EvaluateOperator(evaluator=FakeEvaluator())
    scores = op.execute(candidate={"name": "p1"}, validation_set=[{"c": 1}])
    assert scores["accuracy"] == 0.9
    assert op.validate(candidate={"name": "p1"}, validation_set=[{"c": 1}])
    assert not op.validate(candidate={"name": "p1"}, validation_set=[])


def test_commit_creates_version_with_manager():
    from types import SimpleNamespace  # noqa: F401

    vm = VersionManager()
    op = CommitOperator(version_manager=vm)
    new_ver = op.execute(
        resource=SimpleNamespace(name="p1", resource_type="prompt"),
        parent_version="v1.0.0",
        commit_message="auto", evaluation_scores={"accuracy": 0.9},
    )
    assert new_ver.startswith("v1.0.0-v")
    history = vm.get_version_history("p1")
    assert len(history) == 1
    assert history[0].parent_version == "v1.0.0"


def test_rollback_operator_via_collection():
    coll = ResourceCollection(resource_type=None)  # type: ignore
    op = RollbackOperator(resource_collection=coll)
    ok = op.execute(resource_name="p1", target_version="v1.0.0")
    # collection empty -> rollback returns False
    assert ok is False
    assert op.validate(resource_name="p1", target_version="v1.0.0")
    assert not op.validate(resource_name=None, target_version="v1.0.0")


def test_evolve_full_loop_success():
    vm = VersionManager()

    class FakeLLM:
        def generate(self, prompt):
            return {
                "hypothesis": "tool prompt unclear",
                "confidence": 0.9,
                "target_resources": ["p1"],
            }

    class FakeOptimizer:
        def optimize(self, resource, plan):
            # SEPL passes the selected *name* (str) into Improve; wrap it back
            # into an object so downstream Commit/Evaluate can read .name.
            from types import SimpleNamespace

            return SimpleNamespace(
                name=resource, resource_type="prompt", optimized=True,
            )

    class FakeEvaluator:
        def evaluate(self, candidate, validation_set):
            return {"accuracy": 0.95, "confidence": 0.9}

    loop = SEPLEvolutionLoop(
        reflect_op=ReflectOperator(llm_client=FakeLLM()),
        improve_op=ImproveOperator(optimizer=FakeOptimizer()),
        evaluate_op=EvaluateOperator(evaluator=FakeEvaluator()),
        commit_op=CommitOperator(version_manager=vm),
    )
    result = loop.evolve(
        failure_context={"error": "tool failed", "resource_name": "p1"},
        candidates=[{"name": "p1", "evolvable": True, "failure_count": 2}],
        validation_set=[{"case": 1}, {"case": 2}],
        current_version="v1.0.0",
    )
    assert isinstance(result, EvolutionResult)
    assert result.success is True
    assert result.new_version is not None
    assert result.evaluation_scores["accuracy"] == 0.95
    # Reflect/Improve/Evaluate/Commit each append one trace (Select is stateless)
    assert len(result.traces) == 4
    # history recorded
    assert len(loop.get_evolution_history()) == 4


def test_evolve_reflect_validation_failure():
    loop = SEPLEvolutionLoop()
    result = loop.evolve(
        failure_context={"foo": "no error field"},
        candidates=[{"name": "p1", "evolvable": True}],
        validation_set=[{"c": 1}],
        current_version="v1.0.0",
    )
    assert result.success is False
    assert "Reflect" in result.error


def test_evolve_no_candidates():
    loop = SEPLEvolutionLoop()
    result = loop.evolve(
        failure_context={"error": "x"},
        candidates=[],
        validation_set=[{"c": 1}],
        current_version="v1.0.0",
    )
    assert result.success is False
    assert "Select" in result.error


def test_evolve_select_chooses_nothing():
    loop = SEPLEvolutionLoop()
    # candidates that score <= 0.5 (not evolvable, not in target, no failures)
    result = loop.evolve(
        failure_context={"error": "x"},
        candidates=[{"name": "p2", "evolvable": False, "failure_count": 0}],
        validation_set=[{"c": 1}],
        current_version="v1.0.0",
    )
    assert result.success is False
    assert "未选择任何变量" in result.error


def test_loop_rollback_delegates():
    coll = ResourceCollection(resource_type=None)  # type: ignore
    loop = SEPLEvolutionLoop(
        rollback_op=RollbackOperator(resource_collection=coll),
    )
    assert loop.rollback("p1", "v1.0.0") is False


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
