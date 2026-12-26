"""Core analyzer entry with pre-analysis evidence freshness guard."""

import logging
import os
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger("yzt.core.analyzer")

# Performance observability baseline (Step 1)
performance_metrics: Dict[str, Any] = {
    "avg_execution_time": 0.0,
    "call_depth_distribution": {},
    "total_calls": 0,
    "max_depth": 0,
}

_FRESHNESS_GUARD = None


def _freshness_guard_ready() -> bool:
    """Lazily check the evolved analyzer evidence freshness guard once."""
    global _FRESHNESS_GUARD
    if _FRESHNESS_GUARD is None:
        try:
            from auto_evolve.engine import feature_registry
            _FRESHNESS_GUARD = (
                feature_registry.get_feature("analyzer_evidence_freshness_guard") is not None
            )
        except Exception:  # noqa: BLE001
            _FRESHNESS_GUARD = False
    return bool(_FRESHNESS_GUARD)


def _guard_disabled() -> bool:
    return os.environ.get("YZT_ANALYZER_EVIDENCE_GUARD", "1").strip().lower() in (
        "0",
        "false",
        "no",
    )


def evaluate_evidence_freshness(
    analysis_request: Dict[str, Any],
    cached_evidence: Optional[Dict[str, Any]] = None,
    context_snapshot: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """Ask the evolved freshness guard whether cached evidence may be reused."""
    if _guard_disabled():
        return None
    if not _freshness_guard_ready():
        return None
    try:
        from auto_evolve.engine import feature_registry
        result = feature_registry.call("analyzer_evidence_freshness_guard", analysis_request, cached_evidence, context_snapshot)
        return result if isinstance(result, dict) else None
    except Exception as exc:  # noqa: BLE001
        logger.debug("[Analyzer] evidence freshness guard skipped: %s", exc)
        return None


def analyze(
    analysis_request: Dict[str, Any],
    cached_evidence: Optional[Dict[str, Any]] = None,
    compute: Optional[Callable[[Dict[str, Any]], Any]] = None,
    context_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Analysis entry: consult freshness guard before reuse or recomputation.

    Degrades safely to a full recompute when the guard is disabled, unavailable
    or raises; never mutates the caller's request or cached evidence.
    """
    performance_metrics["total_calls"] = int(performance_metrics.get("total_calls", 0)) + 1
    guard = evaluate_evidence_freshness(analysis_request, cached_evidence, context_snapshot)
    guarded = isinstance(guard, dict) and guard.get("decision") in (
        "reuse",
        "incremental_recompute",
        "full_recompute",
    )
    if guarded:
        decision = guard.get("decision")
        recompute = bool(guard.get("recompute", decision != "reuse"))
        invalid_reasons = guard.get("invalid_reasons", [])
    elif _guard_disabled():
        decision = "full_recompute"
        recompute = True
        invalid_reasons = ["guard_disabled"]
    else:
        decision = "full_recompute"
        recompute = True
        invalid_reasons = ["guard_unavailable"]

    if decision == "reuse":
        cached_result = cached_evidence.get("analysis") if isinstance(cached_evidence, dict) else None
        return {
            "decision": "reuse",
            "recompute": False,
            "invalid_reasons": [],
            "result": cached_result,
            "guard": guard,
        }

    result = compute(analysis_request) if callable(compute) else None
    return {
        "decision": decision,
        "recompute": recompute,
        "invalid_reasons": invalid_reasons,
        "result": result,
        "guard": guard,
    }
