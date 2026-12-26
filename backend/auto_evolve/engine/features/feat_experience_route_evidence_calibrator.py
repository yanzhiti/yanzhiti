import math
from collections.abc import Mapping

NAME = "experience_route_evidence_calibrator"
CAPABILITY = "为体验路由器将候选通道的静态亲和度与历史反馈信用、近期失败证据及上下文压力统一校准为可解释的通道排序与降级决策，避免高亲和低收益通道垄断候选列表。"
CONSUMER = "dual_model_gateway/experience_router.py"


def _finite_number(value, default=0.0):
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _channel_of(item):
    if isinstance(item, Mapping):
        value = item.get("channel", item.get("name", item.get("id", "")))
    else:
        value = item
    return value if isinstance(value, str) else str(value)


def _profile_for(feedback_profiles, channel):
    if not isinstance(feedback_profiles, Mapping):
        return {}
    profile = feedback_profiles.get(channel, {})
    return profile if isinstance(profile, Mapping) else {}


def _feedback_stats(profile):
    successes = max(0.0, _finite_number(profile.get("successes", 0)))
    failures = max(0.0, _finite_number(profile.get("failures", 0)))
    explicit_total = profile.get("total", profile.get("samples", None))
    total = max(0.0, _finite_number(explicit_total, successes + failures))
    total = max(total, successes + failures)
    if total <= 0.0:
        return 0.0, 0.0, False
    rate = _clamp(successes / total)
    # A small Bayesian prior keeps tiny samples from looking like proven credit.
    smoothed = (successes + 1.0) / (total + 2.0)
    return rate, smoothed, True


def _failure_counts(failure_evidence):
    counts = {}
    if not isinstance(failure_evidence, (list, tuple)):
        return counts
    for item in failure_evidence:
        if isinstance(item, Mapping):
            channel = _channel_of(item)
            weight = _finite_number(item.get("weight", item.get("severity", 1.0)), 1.0)
            weight = max(0.0, weight)
            # Explicitly non-failure records should not be treated as failures.
            status = str(item.get("status", item.get("outcome", "failure"))).lower()
            if status in {"success", "ok", "passed", "verified"}:
                weight = 0.0
        else:
            channel = _channel_of(item)
            weight = 1.0
        if channel:
            counts[channel] = counts.get(channel, 0.0) + weight
    return counts


def _context_pressure(context_signals):
    if not isinstance(context_signals, Mapping):
        return 0.0
    values = []
    for key in ("pressure", "context_pressure", "load", "latency_pressure", "failure_pressure"):
        if key in context_signals:
            values.append(_clamp(_finite_number(context_signals.get(key), 0.0)))
    for key in ("context_length", "context_tokens", "token_count"):
        if key in context_signals:
            tokens = max(0.0, _finite_number(context_signals.get(key), 0.0))
            budget = max(1.0, _finite_number(context_signals.get("context_budget", 8192), 8192))
            values.append(_clamp(tokens / budget))
    return max(values) if values else 0.0


def run(candidates: list[dict], feedback_profiles: dict, failure_evidence: list[dict], context_signals: dict | None = None) -> dict:
    """Calibrate candidate channels without mutating any caller-owned input."""
    if not isinstance(candidates, (list, tuple)) or not candidates:
        return {"ranking": [], "demotion": [], "exploration": []}

    failures = _failure_counts(failure_evidence)
    pressure = _context_pressure(context_signals)
    records = {}
    order = []

    for index, candidate in enumerate(candidates):
        if isinstance(candidate, Mapping):
            channel = _channel_of(candidate)
            affinity_raw = candidate.get("affinity", candidate.get("score", 0.5))
            affinity = _clamp(_finite_number(affinity_raw, 0.5))
            reliability = _clamp(_finite_number(candidate.get("reliability", 1.0), 1.0))
        else:
            channel = _channel_of(candidate)
            affinity = 0.5
            reliability = 1.0
        if not channel or channel in records:
            continue

        profile = _profile_for(feedback_profiles, channel)
        success_rate, smoothed_rate, has_feedback = _feedback_stats(profile)
        total = max(0.0, _finite_number(profile.get("successes", 0))) + max(
            0.0, _finite_number(profile.get("failures", 0))
        )
        recent_failures = failures.get(channel, 0.0)
        failure_penalty = min(0.65, 0.12 * recent_failures)
        conflict = bool(has_feedback and success_rate >= 0.6 and recent_failures >= 2.0)

        if has_feedback:
            # Credit is deliberately strong enough to override misleading static affinity.
            credit_component = 0.65 * smoothed_rate + 0.35 * success_rate
            score = 0.42 * affinity + 0.58 * credit_component
        else:
            # Unseen channels receive a bounded exploration score, never a free pass to first.
            score = 0.55 * affinity + 0.12

        score = score * (0.85 + 0.15 * reliability)
        score -= failure_penalty
        if conflict:
            score -= 0.18
        score -= pressure * (0.08 + 0.18 * min(1.0, recent_failures / 3.0))
        score = _clamp(score)

        demote = bool(
            recent_failures >= 3.0
            or (recent_failures >= 2.0 and has_feedback and success_rate < 0.5)
            or (has_feedback and total >= 5.0 and success_rate < 0.3)
        )
        records[channel] = {
            "score": score,
            "affinity": affinity,
            "has_feedback": has_feedback,
            "recent_failures": recent_failures,
            "demote": demote,
            "conflict": conflict,
            "index": index,
        }
        order.append(channel)

    def sort_key(channel):
        item = records[channel]
        # Demoted channels always follow non-demoted channels; ties are deterministic.
        return (
            1 if item["demote"] else 0,
            -round(item["score"], 12),
            item["index"],
            channel,
        )

    ranking = sorted(order, key=sort_key)
    demotion = sorted(
        [channel for channel in order if records[channel]["demote"]],
        key=lambda channel: (
            -records[channel]["recent_failures"],
            records[channel]["score"],
            records[channel]["index"],
            channel,
        ),
    )

    # Reserve at most one bounded exploration slot among non-demoted, unseen channels.
    exploration_pool = [
        channel
        for channel in ranking
        if not records[channel]["demote"] and not records[channel]["has_feedback"]
    ]
    exploration = exploration_pool[:1]

    return {
        "ranking": ranking,
        "demotion": demotion,
        "exploration": exploration,
    }
