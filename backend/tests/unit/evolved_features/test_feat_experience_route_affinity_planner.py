# -*- coding: utf-8 -*-
"""Self-tests for feat_experience_route_affinity_planner."""

import copy

from auto_evolve.engine.features.feat_experience_route_affinity_planner import run


def test_higher_success_and_match_ranks_first():
    exp = [
        {"route": "small", "successes": 1, "failures": 9, "task_tags": ["a"]},
        {"route": "large", "successes": 9, "failures": 1, "task_tags": ["a"]},
    ]
    out = run(exp, {"tags": ["a"]}, ["small", "large"])
    assert out["ordered"][0] == "large"
    assert out["fallback_order"] == ["small"]


def test_disabled_routes_removed_and_only_candidates_returned():
    out = run([], {}, ["a", "b", "c"], {"disabled": ["b"]})
    assert set(out["ordered"]) <= {"a", "c"}
    assert "b" not in out["ordered"]


def test_empty_candidates_and_determinism():
    assert run([], {}, [])["ordered"] == []
    args = ([{"route": "a", "successes": 1, "failures": 1}], {"tags": ["t"]}, ["a", "b"])
    before = copy.deepcopy(args)
    assert run(*args) == run(*args)
    assert args == before
