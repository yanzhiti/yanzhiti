# -*- coding: utf-8 -*-
"""JSON utilities with corruption recovery."""
import json
import logging

logger = logging.getLogger(__name__)

_NOT_DICT_MSG = "File %s parsed as %s, not dict; returning {}."
_NOT_DICT_RAW_MSG = "File %s raw_decode recovered %s, not dict; returning {}."


def safe_json_loads(content: str, filepath: str = "") -> dict:
    """Parse JSON with corruption recovery.

    Attempts standard ``json.loads`` first.  If that fails
    (e.g. trailing garbage from concurrent writes or LLM
    editing errors), falls back to ``raw_decode`` to extract
    the first valid JSON object.  If the content is completely
    unparseable, returns an empty dict and logs a warning so
    callers never crash.

    Args:
        content: Raw file content.
        filepath: Used only for log messages.

    Returns:
        Parsed dict, or ``{}`` when beyond recovery.
    """
    try:
        result = json.loads(content)
        if not isinstance(result, dict):
            logger.warning(
                _NOT_DICT_MSG,
                filepath,
                type(result).__name__,
            )
            return {}
        return result
    except json.JSONDecodeError:
        pass

    # Try to extract the first valid JSON object.
    try:
        result, _ = json.JSONDecoder().raw_decode(content)
        if not isinstance(result, dict):
            logger.warning(
                _NOT_DICT_RAW_MSG,
                filepath,
                type(result).__name__,
            )
            return {}
        logger.warning(
            "File %s had corrupted JSON. "
            "Recovered first valid object via raw_decode.",
            filepath,
        )
        return result
    except json.JSONDecodeError:
        logger.warning(
            "File %s is completely corrupted and could "
            "not be recovered. Returning empty dict.",
            filepath,
        )
        return {}


class CycleDetectedError(ValueError):
    """Raised by :func:`safe_json_dumps` when the input contains a
    reference cycle (e.g. ``a["self"] = a``).

    This prevents ``ValueError: Circular reference detected`` from
    surfacing as an opaque crash and gives callers a typed exception
    they can recover from (skip the field, log, etc.).
    """


_DEFAULT_MAX_DEPTH = 1000


def safe_json_dumps(
    obj: object,
    *,
    default=None,
    max_depth: int = _DEFAULT_MAX_DEPTH,
    **kwargs,
) -> str:
    """Serialize ``obj`` to JSON with cycle detection (#128).

    Behaves like :func:`json.dumps`, but raises
    :class:`CycleDetectedError` *before* hitting ``json.dumps`` if the
    object graph contains a reference cycle.  This lets callers
    distinguish "cyclic state_dict" from "genuinely unserializable type".

    Uses a per-recursion-path stack of ``id()`` values, so DAGs
    (the same dict referenced from two siblings) are **not** flagged
    as cycles — only true back-edges are.

    Args:
        obj: Object to serialize.
        default: Passed through to :func:`json.dumps` for non-standard
            types (e.g. ``default=str``).
        max_depth: Max nesting depth.  Pathological depth raises
            :class:`CycleDetectedError` instead of overflowing the stack.
        **kwargs: Forwarded to :func:`json.dumps`
            (``ensure_ascii``, ``indent``, etc.).

    Returns:
        JSON string.

    Raises:
        CycleDetectedError: If a cycle or excessive depth is detected.
    """
    path_stack: list[int] = []

    def _walk(o: object, depth: int) -> object:
        if depth > max_depth:
            raise CycleDetectedError(
                f"max_depth {max_depth} exceeded at depth {depth}; "
                f"possible runaway nesting.",
            )
        # Only containers can form a cycle; scalars pass through.
        if isinstance(o, (dict, list, tuple, set, frozenset)):
            oid = id(o)
            if oid in path_stack:
                raise CycleDetectedError(
                    f"cycle detected: object id={oid} "
                    f"appears in its own containment path "
                    f"(depth {depth}).",
                )
            path_stack.append(oid)
            try:
                if isinstance(o, dict):
                    return {k: _walk(v, depth + 1) for k, v in o.items()}
                if isinstance(o, (list, tuple)):
                    return [_walk(v, depth + 1) for v in o]
                # set / frozenset: JSON has no set, emit as list.
                return [_walk(v, depth + 1) for v in o]
            finally:
                path_stack.pop()
        # Non-container: pass through unchanged.  json.dumps's own
        # ``default`` hook handles exotic types (datetime, etc.).
        return o

    cleaned = _walk(obj, 0)

    def _default(o: object) -> object:
        if default is not None:
            return default(o)
        raise TypeError(
            f"Object of type {type(o).__name__} is not JSON serializable",
        )

    return json.dumps(cleaned, default=_default, **kwargs)
