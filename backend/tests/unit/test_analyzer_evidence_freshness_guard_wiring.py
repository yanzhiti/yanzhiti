# -*- coding: utf-8 -*-
"""Wiring tests for analyzer_evidence_freshness_guard in core/analyzer.py."""

from auto_evolve.engine import feature_registry
from core import analyzer
from core.analyzer import analyze


def test_reuse_decision_skips_recompute():
    request = {
        "source_fingerprint": "s1",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "max_age": 10,
        "age": 3,
    }
    cached = {
        "source_fingerprint": "s1",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "age": 3,
        "analysis": {"summary": "cached"},
    }
    calls = []

    def compute(req):
        calls.append(req)
        return {"summary": "fresh"}

    out = analyze(request, cached, compute=compute)
    assert out["decision"] == "reuse"
    assert out["recompute"] is False
    assert out["invalid_reasons"] == []
    assert out["result"] == {"summary": "cached"}
    assert calls == []


def test_fingerprint_mismatch_triggers_full_recompute():
    request = {
        "source_fingerprint": "s2",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "max_age": 10,
        "age": 3,
    }
    cached = {
        "source_fingerprint": "s1",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "age": 3,
        "analysis": {"summary": "cached"},
    }
    calls = []

    def compute(req):
        calls.append(req)
        return {"summary": "fresh"}

    out = analyze(request, cached, compute=compute)
    assert out["decision"] == "full_recompute"
    assert out["recompute"] is True
    assert out["invalid_reasons"] == ["source_fingerprint_mismatch"]
    assert out["result"] == {"summary": "fresh"}
    assert len(calls) == 1


def test_real_registry_end_to_end():
    request = {
        "source_fingerprint": "s1",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "max_age": 10,
        "age": 3,
    }
    cached = {
        "source_fingerprint": "s1",
        "input_fingerprint": "i1",
        "config_fingerprint": "c1",
        "age": 3,
    }
    out = analyze(request, cached)
    assert out["decision"] == "reuse"
    assert out["recompute"] is False
    assert out["guard"]["invalid_reasons"] == []

    changed = dict(request, input_fingerprint="i2")
    out2 = analyze(changed, cached)
    assert out2["decision"] == "incremental_recompute"
    assert out2["recompute"] is True
    assert out2["invalid_reasons"] == ["input_fingerprint_mismatch"]


def test_guard_exception_is_isolated(monkeypatch):
    real_call = feature_registry.call

    def wrapped(name, *args, **kwargs):
        if name == "analyzer_evidence_freshness_guard":
            raise RuntimeError("guard down")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    monkeypatch.setattr(analyzer, "_FRESHNESS_GUARD", True)
    out = analyze({"source_fingerprint": "s1"}, None, compute=lambda req: "recomputed")
    assert out["decision"] == "full_recompute"
    assert out["recompute"] is True
    assert out["invalid_reasons"] == ["guard_unavailable"]
    assert out["result"] == "recomputed"


def test_env_disable_skips_guard(monkeypatch):
    monkeypatch.setenv("YZT_ANALYZER_EVIDENCE_GUARD", "0")
    out = analyze({"source_fingerprint": "s1"}, None, compute=lambda req: "recomputed")
    assert out["decision"] == "full_recompute"
    assert out["recompute"] is True
    assert out["invalid_reasons"] == ["guard_disabled"]
    assert out["guard"] is None
    assert out["result"] == "recomputed"
