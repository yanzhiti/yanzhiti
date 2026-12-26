"""Pre-analysis freshness, consistency, and reusability guard for analyzer evidence."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional

NAME = "analyzer_evidence_freshness_guard"
CAPABILITY = "为 core/analyzer.py 在分析前对输入证据与代码上下文做新鲜度、一致性和可复用性诊断，输出确定性的复用、增量重算或全量重算决策及失效原因，避免基于过期或错配证据产生分析结论。"
CONSUMER = "core/analyzer.py"

_FINGERPRINT_FIELDS = (
    "source_fingerprint",
    "input_fingerprint",
    "config_fingerprint",
)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_missing_fingerprint(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value == "")


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _first_present(mappings: List[Mapping[str, Any]], key: str) -> Any:
    for mapping in mappings:
        if key in mapping:
            return mapping[key]
    return None


def _is_expired(
    request: Mapping[str, Any],
    cached: Mapping[str, Any],
    context: Mapping[str, Any],
    effective_age: Any,
) -> bool:
    if isinstance(cached.get("expired"), bool) and cached["expired"]:
        return True
    if isinstance(cached.get("is_expired"), bool) and cached["is_expired"]:
        return True

    max_age = _first_present([request, context], "max_age")
    if max_age is None:
        max_age = _first_present([cached], "max_age")

    if _is_number(max_age) and _is_number(effective_age):
        return effective_age > max_age

    ttl = _first_present([request, cached, context], "ttl")
    if _is_number(ttl) and _is_number(effective_age):
        return effective_age > ttl

    expires_at = _first_present([cached], "expires_at")
    now = _first_present([request, context], "now")
    if now is None:
        now = _first_present([context], "timestamp")
    if _is_number(expires_at) and _is_number(now):
        return now > expires_at

    return False


def run(
    analysis_request: dict,
    cached_evidence: dict | None,
    context_snapshot: dict | None = None,
) -> dict:
    """Evaluate whether cached analysis evidence can be reused safely.

    The function is deterministic and side-effect free: it only reads its
    arguments and never mutates nested structures.
    """
    request = _as_mapping(analysis_request)
    context = _as_mapping(context_snapshot)
    has_cache = isinstance(cached_evidence, Mapping) and len(cached_evidence) > 0
    cached = _as_mapping(cached_evidence)

    invalid_reasons: List[str] = []
    source_mismatch = False
    input_mismatch = False
    config_mismatch = False

    if not has_cache:
        invalid_reasons.append("cached_evidence_missing")
    else:
        for field in _FINGERPRINT_FIELDS:
            req_value = request.get(field)
            cache_value = cached.get(field)
            if _is_missing_fingerprint(cache_value):
                invalid_reasons.append(f"cached_{field}_missing")
                if field == "source_fingerprint":
                    source_mismatch = True
                elif field == "input_fingerprint":
                    input_mismatch = True
                else:
                    config_mismatch = True
            elif not _is_missing_fingerprint(req_value) and cache_value != req_value:
                invalid_reasons.append(f"{field}_mismatch")
                if field == "source_fingerprint":
                    source_mismatch = True
                elif field == "input_fingerprint":
                    input_mismatch = True
                else:
                    config_mismatch = True

    req_age = request.get("age")
    cache_age = cached.get("age")
    effective_age = req_age if _is_number(req_age) else cache_age
    if effective_age is None and has_cache:
        effective_age = _first_present([context], "age")

    expired = has_cache and _is_expired(request, cached, context, effective_age)
    if expired:
        invalid_reasons.append("evidence_expired")

    # Optional context consistency checks, active only when both sides provide them.
    if has_cache:
        req_ctx_fp = _first_present([request, context], "context_fingerprint")
        cache_ctx_fp = cached.get("context_fingerprint")
        if (
            not _is_missing_fingerprint(req_ctx_fp)
            and not _is_missing_fingerprint(cache_ctx_fp)
            and req_ctx_fp != cache_ctx_fp
        ):
            invalid_reasons.append("context_fingerprint_mismatch")

        req_version = _first_present([request, context], "context_version")
        cache_version = cached.get("context_version")
        if (
            req_version is not None
            and cache_version is not None
            and req_version != cache_version
        ):
            invalid_reasons.append("context_version_mismatch")

    if not invalid_reasons:
        return {
            "decision": "reuse",
            "recompute": False,
            "invalid_reasons": [],
        }

    # Source or configuration changes invalidate derived analysis structure and
    # require a full recomputation. Input-only or freshness-only invalidation can
    # reuse still-valid source/config context for an incremental recomputation.
    full_required = (
        not has_cache
        or source_mismatch
        or config_mismatch
        or "context_fingerprint_mismatch" in invalid_reasons
        or "context_version_mismatch" in invalid_reasons
    )

    if full_required:
        decision = "full_recompute"
    else:
        decision = "incremental_recompute"

    return {
        "decision": decision,
        "recompute": True,
        "invalid_reasons": invalid_reasons,
    }
