import math
from typing import Any, Dict, List, Optional, Tuple

NAME = "processor_payload_repair_planner"
CAPABILITY = "为 core/processor.py 的处理器输入载荷生成确定性的最小修复计划与可重放规范化结果，区分可自动修复字段、需上游补齐字段与必须拒绝的载荷，避免在真实处理前因类型漂移、非有限数值或嵌套结构异常产生不可解释失败。"
CONSUMER = "core/processor.py"

_TYPE_NAMES = {
    "int": int,
    "float": float,
    "str": str,
    "bool": bool,
    "list": list,
    "dict": dict,
}


def _is_non_finite(value: Any) -> bool:
    return isinstance(value, float) and not math.isfinite(value)


def _contains_non_finite(value: Any) -> bool:
    if _is_non_finite(value):
        return True
    if isinstance(value, dict):
        return any(_contains_non_finite(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_contains_non_finite(v) for v in value)
    return False


def _strip_non_finite(value: Any) -> Any:
    if _is_non_finite(value):
        return None
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            if _is_non_finite(v):
                continue
            result[k] = _strip_non_finite(v)
        return result
    if isinstance(value, list):
        return [_strip_non_finite(v) for v in value if not _is_non_finite(v)]
    return value


def _get_path(payload: Dict[str, Any], path: str) -> Tuple[bool, Any]:
    current: Any = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _set_path(payload: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    current = payload
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            return
        current = nxt
    current[parts[-1]] = value


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and not _is_non_finite(value)
    if expected == "str":
        return isinstance(value, str)
    if expected == "bool":
        return isinstance(value, bool)
    if expected == "list":
        return isinstance(value, list)
    if expected == "dict":
        return isinstance(value, dict)
    py_type = _TYPE_NAMES.get(expected)
    if py_type is not None:
        return isinstance(value, py_type)
    return True


def _try_coerce(value: Any, expected: str) -> Tuple[bool, Any]:
    if _is_non_finite(value):
        return False, value
    if expected == "int":
        if isinstance(value, bool):
            return False, value
        if isinstance(value, int):
            return True, value
        if isinstance(value, float):
            if math.isfinite(value) and value.is_integer():
                return True, int(value)
            return False, value
        if isinstance(value, str):
            text = value.strip()
            if text and (text.lstrip("+-").isdigit()):
                try:
                    return True, int(text)
                except (ValueError, OverflowError):
                    return False, value
        return False, value
    if expected == "float":
        if isinstance(value, bool):
            return False, value
        if isinstance(value, (int, float)):
            converted = float(value)
            if math.isfinite(converted):
                return True, converted
            return False, value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return False, value
            try:
                converted = float(text)
            except (ValueError, OverflowError):
                return False, value
            if math.isfinite(converted):
                return True, converted
        return False, value
    if expected == "str":
        if isinstance(value, str):
            return True, value
        if isinstance(value, (int, float, bool)):
            return True, str(value)
        return False, value
    if expected == "bool":
        if isinstance(value, bool):
            return True, value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "yes"):
                return True, True
            if lowered in ("false", "0", "no"):
                return True, False
        return False, value
    if expected == "list":
        if isinstance(value, list):
            return True, value
        return False, value
    if expected == "dict":
        if isinstance(value, dict):
            return True, value
        return False, value
    return False, value


def run(payload: dict, schema: dict | None = None, policy: dict | None = None) -> dict:
    schema = schema if isinstance(schema, dict) else {}
    policy = policy if isinstance(policy, dict) else {}

    required = list(schema.get("required", []) or [])
    types = dict(schema.get("types", {}) or {})
    non_finite_policy = policy.get("non_finite", schema.get("non_finite", "reject"))

    source = payload if isinstance(payload, dict) else {}
    normalized = _strip_non_finite(source) if non_finite_policy == "reject" else _strip_non_finite(source)

    missing_required: List[str] = []
    reject_reasons: List[str] = []
    actions: List[Dict[str, Any]] = []

    for field in required:
        exists, value = _get_path(source, field)
        if not exists or value is None:
            missing_required.append(field)
            reject_reasons.append(f"missing_required:{field}")

    handled_non_finite = set()
    for field in types:
        exists, value = _get_path(source, field)
        if exists and _contains_non_finite(value):
            if non_finite_policy == "reject":
                reject_reasons.append(f"non_finite:{field}")
                handled_non_finite.add(field)

    for field, expected in types.items():
        exists, value = _get_path(source, field)
        if not exists or value is None:
            continue
        if field in handled_non_finite:
            continue
        if _contains_non_finite(value):
            continue
        if _matches_type(value, expected):
            continue
        ok, converted = _try_coerce(value, expected)
        if ok and _matches_type(converted, expected):
            _set_path(normalized, field, converted)
            actions.append({
                "field": field,
                "action": "coerce_type",
                "from": type(value).__name__,
                "to": expected,
            })
        else:
            if field in required and field not in missing_required:
                pass
            is_nested = "." in field
            if is_nested:
                reject_reasons.append(f"type_conflict:{field}")
            else:
                reject_reasons.append(f"invalid_type:{field}")

    # Preserve deterministic ordering aligned with schema/required discovery:
    # missing_required first (in required order), then per-field issues in types order.
    ordered_reasons: List[str] = []
    for field in missing_required:
        reason = f"missing_required:{field}"
        if reason not in ordered_reasons:
            ordered_reasons.append(reason)
    for field in types:
        for prefix in ("invalid_type:", "non_finite:", "type_conflict:"):
            reason = f"{prefix}{field}"
            if reason in reject_reasons and reason not in ordered_reasons:
                ordered_reasons.append(reason)
    for reason in reject_reasons:
        if reason not in ordered_reasons:
            ordered_reasons.append(reason)

    if non_finite_policy != "reject":
        normalized = _strip_non_finite(source)
        for action in actions:
            _set_path(normalized, action["field"], _get_path(normalized, action["field"])[1])

    disposition = "reject" if ordered_reasons else "accept"
    preconditions_met = disposition == "accept"

    return {
        "disposition": disposition,
        "normalized_payload": normalized,
        "actions": actions if disposition == "accept" else [],
        "missing_required": missing_required,
        "reject_reasons": ordered_reasons,
        "preconditions_met": preconditions_met,
    }
