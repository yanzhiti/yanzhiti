# -*- coding: utf-8 -*-
"""Self-tests for feat_gateway_fallback_decision_planner."""

import copy

from auto_evolve.engine.features.feat_gateway_fallback_decision_planner import run


def test_preferred_and_fallbacks_ordered_by_signal():
    plan = run({"id": "r"}, ["a", "b", "c"], {"a": 0.9, "b": 0.5, "c": 0.2},
               {}, [])
    assert plan["preferred"] == "a"
    assert plan["fallbacks"] == ["b", "c"]


def test_failed_and_open_models_excluded():
    plan = run({}, ["a", "b"], {"a": 0.9, "b": 0.8}, {},
               [{"model": "a", "consecutive_failures": 3},
                {"model": "b", "circuit_open": True}])
    assert plan["preferred"] is None and plan["fallbacks"] == []


def test_incomplete_compressed_cache_not_reused():
    plan = run({}, ["a"], {"a": 1.0},
               {"reusable": True, "compressed": True, "context_complete": False}, [])
    assert plan["reuse_cache"] is False


def test_deterministic_and_input_not_mutated():
    ctx = {"id": "x"}
    models = ["a", "b"]
    before = copy.deepcopy((ctx, models))
    assert run(ctx, models, {"a": 1, "b": 1}, {}, []) == run(ctx, models, {"a": 1, "b": 1}, {}, [])
    assert (ctx, models) == before
