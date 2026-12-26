# -*- coding: utf-8 -*-
"""Wiring tests for processor_payload_repair_planner in core/processor.py."""

import math

from auto_evolve.engine import feature_registry
from core.processor import Processor


def test_coerces_type_mismatch_via_repair_planner(monkeypatch):
    real_call = feature_registry.call

    def wrapped(name, *args, **kwargs):
        if name == "processor_payload_contract_guard":
            return {
                "ok": False,
                "violations": [{
                    "path": "age",
                    "kind": "type_mismatch",
                    "detail": "expected int, got str",
                }],
                "suggestions": [],
                "checked_fields": 2,
            }
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    result = proc({"age": "42", "score": 1.5})
    assert result["age"] == 42
    assert result["score"] == 1.5
    plan = proc.last_repair_plan
    assert isinstance(plan, dict)
    assert plan["disposition"] == "accept"
    assert any(a["field"] == "age" and a["action"] == "coerce_type" for a in plan["actions"])


def test_called_on_non_finite_violation_and_records_plan():
    proc = Processor()
    result = proc({"x": math.nan, "keep": 1})
    assert result["keep"] == 1
    assert "x" not in result
    plan = proc.last_repair_plan
    assert isinstance(plan, dict)
    assert plan["disposition"] == "accept"
    assert "x" not in plan["normalized_payload"]


def test_planner_exception_is_isolated(monkeypatch):
    real_call = feature_registry.call
    proc = Processor()

    def wrapped(name, *args, **kwargs):
        if name == "processor_payload_repair_planner":
            raise RuntimeError("planner down")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    result = proc({"x": math.nan})
    assert "x" in result
    assert proc.last_repair_plan is None


def test_env_disable_skips_planner(monkeypatch):
    monkeypatch.setenv("YZT_PAYLOAD_REPAIR_PLANNER", "0")
    proc = Processor()
    result = proc({"x": math.nan})
    assert "x" in result
    assert proc.last_repair_plan is None
