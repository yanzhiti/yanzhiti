# -*- coding: utf-8 -*-
"""Self-tests for feat_processor_payload_contract_guard."""

import copy
import math

from auto_evolve.engine.features.feat_processor_payload_contract_guard import run


def test_valid_payload_has_no_false_positive():
    payload = {"a": 1, "b": "x", "c": [1.0, 2], "d": {"e": True}}
    report = run(payload)
    assert report["ok"] is True
    assert report["violations"] == []


def test_missing_and_type_mismatch_are_located():
    schema = {"required": ["name"], "fields": {"age": {"type": "int"}}}
    report = run({"age": "not-int"}, schema)
    kinds = {(v["path"], v["kind"]) for v in report["violations"]}
    assert ("name", "missing_required") in kinds
    assert ("age", "type_mismatch") in kinds
    assert report["ok"] is False


def test_non_finite_detected_without_schema():
    report = run({"x": math.inf, "nested": {"y": math.nan}})
    paths = {v["path"] for v in report["violations"] if v["kind"] == "non_finite"}
    assert paths == {"x", "nested.y"}


def test_non_serializable_detected():
    report = run({"bad": object()})
    assert any(v["kind"] == "non_serializable" for v in report["violations"])


def test_inputs_not_mutated_and_deterministic():
    payload = {"a": 1, "nested": {"b": math.nan}}
    schema = {"required": ["a"]}
    p_before, s_before = copy.deepcopy(payload), copy.deepcopy(schema)
    first = run(payload, schema)
    second = run(payload, schema)
    assert first == second
    assert payload == p_before
    assert schema == s_before
