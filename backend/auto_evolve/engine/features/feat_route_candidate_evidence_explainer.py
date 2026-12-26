NAME = "route_candidate_evidence_explainer"
CAPABILITY = "为体验路由器把候选通道的亲和度、信用与近期失败证据整理成可解释且确定性的排序理由与降级触发条件，帮助调用方在候选通道间做出可审计选择。"
CONSUMER = "dual_model_gateway/experience_router.py"


def _as_float(value, default=0.0):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result or result in (float("inf"), float("-inf")):
        return default
    return result


def run(candidates: list, feedback: dict, failures: list) -> dict:
    feedback = feedback if isinstance(feedback, dict) else {}
    failures = failures if isinstance(failures, list) else []
    candidates = candidates if isinstance(candidates, list) else []

    failure_counts = {}
    for item in failures:
        if not isinstance(item, dict):
            continue
        channel = item.get("channel", item.get("id"))
        if channel is None:
            continue
        count = item.get("count", 1)
        count = _as_float(count, 0.0)
        failure_counts[channel] = failure_counts.get(channel, 0.0) + max(0.0, count)

    records = []
    for index, candidate in enumerate(candidates):
        if isinstance(candidate, dict):
            cid = candidate.get("id", candidate.get("channel", index))
            affinity = _as_float(candidate.get("affinity", 0.0), 0.0)
            credit_value = candidate.get("credit", None)
        else:
            cid = candidate
            affinity = 0.0
            credit_value = None

        fb = feedback.get(cid, {})
        if not isinstance(fb, dict):
            fb = {}

        if credit_value is None:
            credit_value = fb.get("credit", fb.get("score", 0.5))
        credit = _as_float(credit_value, 0.5)

        fail_count = failure_counts.get(cid, 0.0)
        if fail_count == 0.0:
            fb_fail = fb.get("failures", fb.get("recent_failures", 0))
            fail_count = max(0.0, _as_float(fb_fail, 0.0))

        low_credit = credit < 0.5
        recent_failures = fail_count >= 2.0
        high_credit = credit >= 0.7 and not low_credit and not recent_failures

        reasons = []
        if low_credit:
            reasons.append("low_credit")
        if recent_failures:
            reasons.append("recent_failures")
        if high_credit:
            reasons.append("high_credit")
        if not reasons:
            reasons.append("moderate_credit")

        demote = bool(low_credit or recent_failures)
        effective_affinity = affinity * max(0.0, min(1.0, credit))
        if demote:
            effective_affinity *= 0.5

        records.append(
            {
                "id": cid,
                "index": index,
                "score": effective_affinity,
                "demote": demote,
                "reasons": reasons,
            }
        )

    records.sort(key=lambda r: (r["demote"], -r["score"], r["index"]))

    order = [r["id"] for r in records]
    reasons_map = {r["id"]: list(r["reasons"]) for r in records}
    demote_map = {r["id"]: r["demote"] for r in records}

    return {
        "order": order,
        "reasons": reasons_map,
        "demote": demote_map,
    }
