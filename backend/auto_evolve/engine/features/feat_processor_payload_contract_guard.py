# -*- coding: utf-8 -*-
"""Deterministic payload contract diagnostics for the product processor.

Pure, side-effect free helper used by ``core/processor.py`` before a payload
enters the processing pipeline. It never mutates the input and never performs
I/O; it only reports field-level contract violations and read-only repair
suggestions.
"""

import math

NAME = "processor_payload_contract_guard"
CAPABILITY = (
    "为真实产品处理器提供纯函数式的输入载荷契约诊断与规范化建议，"
    "识别缺失字段、类型漂移、非有限数值与嵌套结构异常并输出可执行的修复优先级"
)
CONSUMER = (
    "core/processor.py Processor.__call__ 在进入 _process 前调用 "
    "feature_registry.call(\"processor_payload_contract_guard\", payload) 做契约预检"
)

_SAFE_SCALARS = (str, int, float, bool, type(None))
_TYPE_ALIASES = {
    "str": str, "string": str, "int": int, "integer": int,
    "float": float, "number": float, "bool": bool, "boolean": bool,
    "dict": dict, "object": dict, "list": list, "array": list,
}
_MAX_DEPTH = 20


def _join(path, key):
    return f"{path}.{key}" if path else str(key)


def _type_ok(value, expected):
    target = _TYPE_ALIASES.get(str(expected or "").strip().lower())
    if target is None:
        return True
    if target is float:
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if target is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if target is bool:
        return isinstance(value, bool)
    if target is str:
        return isinstance(value, str)
    if target is dict:
        return isinstance(value, dict)
    if target is list:
        return isinstance(value, (list, tuple))
    return isinstance(value, target)


def _scan(value, path, depth, violations, suggestions):
    if depth > _MAX_DEPTH:
        violations.append({"path": path or "$", "kind": "too_deep",
                           "detail": f"nesting exceeds {_MAX_DEPTH}"})
        suggestions.append({"path": path or "$", "action": "flatten_structure",
                            "priority": "medium"})
        return
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            violations.append({"path": path or "$", "kind": "non_finite",
                               "detail": "NaN/Infinity is not allowed"})
            suggestions.append({"path": path or "$", "action": "replace_with_finite_number",
                                "priority": "high"})
        return
    if isinstance(value, dict):
        for key in value:
            _scan(value[key], _join(path, key), depth + 1, violations, suggestions)
        return
    if isinstance(value, (list, tuple)):
        for idx, item in enumerate(value):
            _scan(item, _join(path, idx), depth + 1, violations, suggestions)
        return
    violations.append({"path": path or "$", "kind": "non_serializable",
                       "detail": f"unsupported type {type(value).__name__}"})
    suggestions.append({"path": path or "$", "action": "convert_to_json_type",
                        "priority": "high"})


def _schema_checks(payload, schema, violations, suggestions):
    fields = schema.get("fields") if isinstance(schema.get("fields"), dict) else {}
    required = [str(x) for x in (schema.get("required") or []) if str(x).strip()]
    for key, rule in fields.items():
        rule = rule if isinstance(rule, dict) else {}
        if rule.get("required") and str(key) not in required:
            required.append(str(key))
    for key in sorted(set(required)):
        if not isinstance(payload, dict) or key not in payload:
            violations.append({"path": key, "kind": "missing_required",
                               "detail": "required field is absent"})
            suggestions.append({"path": key, "action": "add_field", "priority": "high"})
    if not isinstance(payload, dict):
        return
    for key in sorted(fields):
        if key not in payload:
            continue
        expected = (fields[key] or {}).get("type") if isinstance(fields[key], dict) else fields[key]
        if expected and not _type_ok(payload[key], expected):
            violations.append({"path": key, "kind": "type_mismatch",
                               "detail": f"expected {expected}, got {type(payload[key]).__name__}"})
            suggestions.append({"path": key, "action": "coerce_type", "priority": "high"})


def run(payload: dict, schema: dict | None = None) -> dict:
    """Diagnose ``payload`` against ``schema`` (or built-in safety contract)."""
    violations = []
    suggestions = []
    if not isinstance(payload, dict):
        violations.append({"path": "$", "kind": "root_not_mapping",
                           "detail": f"expected dict, got {type(payload).__name__}"})
        suggestions.append({"path": "$", "action": "wrap_into_mapping", "priority": "high"})
        return {"ok": False, "violations": violations, "suggestions": suggestions,
                "checked_fields": 0}

    _scan(payload, "", 0, violations, suggestions)
    if isinstance(schema, dict):
        _schema_checks(payload, schema, violations, suggestions)

    checked = len(payload)
    violations.sort(key=lambda v: (v.get("path", ""), v.get("kind", "")))
    suggestions.sort(key=lambda s: (s.get("path", ""), s.get("action", "")))
    return {
        "ok": not violations,
        "violations": violations,
        "suggestions": suggestions,
        "checked_fields": checked,
    }
