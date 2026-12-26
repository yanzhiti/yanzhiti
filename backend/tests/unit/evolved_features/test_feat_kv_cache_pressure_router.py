# -*- coding: utf-8 -*-
"""Self-tests for feat_kv_cache_pressure_router."""

import copy

from auto_evolve.engine.features.feat_kv_cache_pressure_router import run


def test_empty_requests_returns_empty_decisions():
    report = run([], 1000, {"default": 500})
    assert report["decisions"] == []
    assert report["ok"] is True


def test_within_budget_is_allowed():
    report = run([{"id": "r1", "context_tokens": 10, "cache_tokens": 5}],
                 100, {"default": 50})
    assert report["decisions"][0]["action"] == "allow"


def test_over_budget_compresses_never_allows():
    report = run([{"id": "r1", "context_tokens": 80, "cache_tokens": 80}],
                 100, {"default": 500})
    assert report["decisions"][0]["action"] == "compress"
    assert report["decisions"][0]["action"] != "allow"


def test_over_model_limit_rejects_never_allows():
    report = run([{"id": "r1", "context_tokens": 600, "cache_tokens": 0,
                   "model": "small"}], 10000,
                 {"small": 512, "default": 4096})
    assert report["decisions"][0]["action"] == "reject"
    assert report["ok"] is False


def test_deterministic_and_input_not_mutated():
    requests = [{"id": "a", "context_tokens": 30, "cache_tokens": 10}]
    limits = {"default": 100}
    before = copy.deepcopy(requests)
    first = run(requests, 100, limits)
    second = run(requests, 100, limits)
    assert first == second
    assert requests == before
