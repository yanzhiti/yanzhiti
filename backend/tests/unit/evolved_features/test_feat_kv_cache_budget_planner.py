# -*- coding: utf-8 -*-
"""Self-tests for feat_kv_cache_budget_planner."""

import copy

from auto_evolve.engine.features.feat_kv_cache_budget_planner import run


def test_budget_never_exceeded():
    segs = [{"id": "a", "tokens": 60, "priority": 0.9},
            {"id": "b", "tokens": 60, "priority": 0.5}]
    out = run(segs, 100)
    assert out["used_tokens"] <= 100
    assert out["ok"] is True


def test_abundant_budget_keeps_all():
    out = run([{"id": "a", "tokens": 10, "priority": 0.1},
               {"id": "b", "tokens": 10, "priority": 0.9}], 100)
    assert [d["action"] for d in out["decisions"]] == ["keep", "keep"]


def test_scarce_budget_compresses_low_priority_first():
    out = run([{"id": "high", "tokens": 50, "priority": 1.0},
               {"id": "low", "tokens": 50, "priority": 0.1}], 50)
    by_id = {d["id"]: d for d in out["decisions"]}
    assert by_id["high"]["action"] == "keep"
    assert by_id["low"]["action"] in ("drop", "compress")


def test_empty_and_deterministic_input_unchanged():
    assert run([], 10)["decisions"] == []
    segs = [{"id": "a", "tokens": 5, "priority": 0.5}]
    before = copy.deepcopy(segs)
    assert run(segs, 10) == run(segs, 10)
    assert segs == before
