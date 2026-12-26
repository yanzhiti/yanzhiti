# -*- coding: utf-8 -*-
"""TDD tests for safe_json_dumps with cycle detection (#128).

Covers:
- Normal objects serialize fine
- Self-referencing object raises CycleDetectedError
- Mutual references raise CycleDetectedError
- Custom default fallback still works for non-serializable (no cycle)
- Max depth protection prevents stack overflow on deep nesting
"""

import json

import pytest

from yanzhiti.utils.json_utils import (
    CycleDetectedError,
    safe_json_dumps,
)


class TestSafeJsonDumpsBasic:
    def test_serializes_plain_dict(self):
        assert json.loads(safe_json_dumps({"a": 1})) == {"a": 1}

    def test_serializes_nested_structures(self):
        data = {"list": [1, 2, {"k": "v"}], "nested": {"x": [True]}}
        assert json.loads(safe_json_dumps(data)) == data

    def test_serializes_empty(self):
        assert safe_json_dumps({}) == "{}"
        assert safe_json_dumps([]) == "[]"

    def test_handles_unicode(self):
        result = safe_json_dumps({"msg": "中文"})
        assert json.loads(result)["msg"] == "中文"

    def test_default_fallback_for_unknown_types(self):
        class Color:
            def __init__(self, name):
                self.name = name

            def __str__(self):
                return self.name

        data = {"color": Color("red")}
        result = safe_json_dumps(data, default=str)
        assert json.loads(result)["color"] == "red"


class TestCycleDetection:
    def test_self_reference_raises(self):
        a: dict = {}
        a["self"] = a
        with pytest.raises(CycleDetectedError) as exc_info:
            safe_json_dumps(a)
        assert "cycle" in str(exc_info.value).lower()

    def test_mutual_reference_raises(self):
        a: dict = {}
        b: dict = {"a": a}
        a["b"] = b
        with pytest.raises(CycleDetectedError):
            safe_json_dumps(a)

    def test_list_self_reference_raises(self):
        lst: list = []
        lst.append(lst)
        with pytest.raises(CycleDetectedError):
            safe_json_dumps(lst)

    def test_deep_nested_no_cycle_serializes(self):
        """Deep but acyclic structures must still serialize."""
        data: dict = {}
        current = data
        for i in range(100):
            current["child"] = {}
            current = current["child"]
        current["value"] = "leaf"
        result = safe_json_dumps(data)
        parsed = json.loads(result)
        # Walk down 100 levels
        node = parsed
        for _ in range(100):
            node = node["child"]
        assert node["value"] == "leaf"

    def test_shared_reference_not_cycle(self):
        """Same object referenced twice (DAG) is NOT a cycle."""
        shared = {"id": 1}
        data = {"a": shared, "b": shared}
        # json.dumps by default handles shared refs fine (no cycle).
        result = safe_json_dumps(data)
        parsed = json.loads(result)
        assert parsed["a"] == {"id": 1}
        assert parsed["b"] == {"id": 1}

    def test_error_message_contains_path_hint(self):
        a: dict = {}
        a["self"] = a
        with pytest.raises(CycleDetectedError) as exc_info:
            safe_json_dumps(a)
        msg = str(exc_info.value)
        # Should hint at where the cycle is
        assert "self" in msg or "cycle" in msg.lower()


class TestMaxDepth:
    def test_max_depth_protection(self):
        """Pathological depth should not cause stack overflow."""
        data: dict = {}
        current = data
        for _ in range(10000):
            current["child"] = {}
            current = current["child"]

        with pytest.raises((CycleDetectedError, ValueError)):
            safe_json_dumps(data, max_depth=50)
