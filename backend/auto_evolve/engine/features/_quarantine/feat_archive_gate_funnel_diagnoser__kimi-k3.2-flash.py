"""Archive-gate funnel attribution and deterministic quota planning."""
NAME = "archive_gate_funnel_diagnoser__kimi-k3.2-flash"
CAPABILITY = "将近期归档门拒画像、自适应门控参数与失败签名封锁账本联合归因到提案生成、预检拦截、评估无提升与门控节流四类漏斗阶段，并输出各阶段的可执行放行预算与候选供给配额建议。"
CONSUMER = "auto_evolve/engine/llm_rsi.py"

_SUPPLY = {"trivial_or_no_net_code_diff", "no_py_target_files"}
_PREFLIGHT = {"patch_intent_preflight_reject", "preflight_reject", "preflight_blocked", "invalid_target", "non_py_target"}
_FITNESS = {"fitness_no_lift:NEUTRAL", "fitness_no_lift", "no_lift", "neutral", "fitness_neutral", "low_adoption"}
_THROTTLE = {"gate_throttled", "throttled", "rate_limited", "daily_cap_reached", "progressive_cap_reached", "cooldown"}
_STAGES = ("proposal_generation", "preflight", "fitness", "gate_throttling")


def _num(value, default=0.0):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else default
    except (TypeError, ValueError, OverflowError):
        return default


def _int(value, default=0):
    return max(0, int(_num(value, default)))


def _reason(item):
    if isinstance(item, dict):
        for key in ("reason", "gate_reason", "reject_reason", "code", "status"):
            if item.get(key) is not None:
                return str(item[key])
    return str(item or "")


def _stage(reason):
    text = reason.lower()
    if reason in _SUPPLY or any(k in text for k in ("trivial", "no_net_code", "no_py_target", "empty_diff")):
        return "proposal_generation"
    if reason in _PREFLIGHT or "preflight" in text:
        return "preflight"
    if reason in _FITNESS or any(k in text for k in ("fitness", "no_lift", "neutral", "adoption")):
        return "fitness"
    if reason in _THROTTLE or any(k in text for k in ("throttl", "rate_limit", "daily_cap", "cooldown")):
        return "gate_throttling"
    return "preflight"


def _blocked(ledger):
    targets, signatures = set(), set()
    if not isinstance(ledger, dict):
        return targets, signatures
    for key in ("blocked_targets", "banned_targets", "targets"):
        value = ledger.get(key)
        if isinstance(value, dict):
            targets.update(str(k) for k, v in value.items() if v is not False and v is not None)
        elif isinstance(value, (list, tuple, set)):
            targets.update(str(v.get("target", v.get("file", ""))) if isinstance(v, dict) else str(v) for v in value)
    for key in ("blocked_signatures", "banned_signatures", "signatures", "blocked"):
        value = ledger.get(key)
        if isinstance(value, dict):
            signatures.update(str(k) for k, v in value.items() if v is not False and v is not None)
        elif isinstance(value, (list, tuple, set)):
            signatures.update(str(v.get("signature", v.get("id", ""))) if isinstance(v, dict) else str(v) for v in value)
    for key in ("entries", "records", "failures"):
        for row in ledger.get(key) or []:
            if isinstance(row, dict) and (row.get("blocked") or row.get("is_blocked") or row.get("status") == "blocked"):
                if row.get("target") is not None:
                    targets.add(str(row["target"]))
                if row.get("signature") is not None:
                    signatures.add(str(row["signature"]))
    targets.discard("")
    signatures.discard("")
    return targets, signatures


def _candidate_blocked(candidate, targets, signatures):
    if not isinstance(candidate, dict):
        return False
    target = str(candidate.get("target", candidate.get("file", candidate.get("target_file", ""))))
    signature = str(candidate.get("signature", candidate.get("failure_signature", candidate.get("intent_signature", ""))))
    return (bool(target) and target in targets) or (bool(signature) and signature in signatures)


def run(gate_digest: dict, gate_policy: dict, failure_ledger: dict, recent_candidates: list | None = None) -> dict:
    digest = gate_digest if isinstance(gate_digest, dict) else {}
    policy = gate_policy if isinstance(gate_policy, dict) else {}
    raw_counts = digest.get("reasons", digest.get("reason_counts", digest.get("rejections", digest.get("counts", {}))))
    counts = {s: 0 for s in _STAGES}
    dominant = {s: ("", 0) for s in _STAGES}
    if isinstance(raw_counts, dict):
        for reason, value in sorted(raw_counts.items(), key=lambda kv: str(kv[0])):
            weight = _int(value.get("count", value.get("n", 0))) if isinstance(value, dict) else _int(value)
            stage = _stage(str(reason))
            counts[stage] += weight
            if weight > dominant[stage][1]:
                dominant[stage] = (str(reason), weight)
    elif isinstance(raw_counts, list):
        for item in raw_counts:
            reason = _reason(item)
            stage = _stage(reason)
            counts[stage] += 1
            dominant[stage] = (reason, dominant[stage][1] + 1)
    total = sum(counts.values())
    max_per_day = _int(policy.get("max_per_day", policy.get("daily_max", 10)), 10)
    progressive = _int(policy.get("progressive_max_per_day", max_per_day), max_per_day)
    progressive_quota = min(max_per_day, progressive)
    targets, signatures = _blocked(failure_ledger)
    candidates = recent_candidates if isinstance(recent_candidates, list) else []
    safe = [c for c in candidates if not _candidate_blocked(c, targets, signatures)]
    blocked_n = len(candidates) - len(safe)
    supply_total = counts["proposal_generation"] + counts["preflight"]
    fitness_total = counts["fitness"]
    pre_share = supply_total / total if total else 0.0
    fit_share = fitness_total / total if total else 0.0
    throttle_budget = min(max_per_day, max(0, max_per_day - progressive_quota)) if counts["gate_throttling"] else 0
    release_budget = {s: 0 for s in _STAGES}
    release_budget["proposal_generation"] = min(max_per_day, max(0, max_per_day - progressive_quota)) if supply_total else 0
    release_budget["preflight"] = min(max_per_day, supply_total) if supply_total else 0
    release_budget["fitness"] = min(max_per_day, max(1, int(round(max_per_day * fit_share)))) if fitness_total else 0
    release_budget["gate_throttling"] = throttle_budget
    base_supply = max(0, max_per_day - blocked_n)
    supply_quota = {
        "proposal_generation": min(base_supply, max(0, int(round(base_supply * (0.5 + 0.5 * pre_share))))),
        "preflight": min(base_supply, max(1 if base_supply else 0, int(round(base_supply * 0.5)))),
        "fitness": min(base_supply, max(0, int(round(base_supply * (1.0 - pre_share) * 0.5)))),
        "gate_throttling": min(base_supply, progressive_quota),
    }
    supply_quota["progressive_channel"] = progressive_quota
    primary = max(_STAGES, key=lambda s: (counts[s], -_STAGES.index(s))) if total else "proposal_generation"
    retry_candidates = []
    for c in safe:
        item = dict(c) if isinstance(c, dict) else {"value": c}
        item["retry"] = False
        item["action"] = "generate_new_intent"
        retry_candidates.append(item)
    return {
        "stage_counts": counts,
        "stage_shares": {s: (counts[s] / total if total else 0.0) for s in _STAGES},
        "dominant_reasons": {s: dominant[s][0] for s in _STAGES},
        "primary_stage": primary,
        "attribution": {
            "pre_evaluation_supply": counts["proposal_generation"] + counts["preflight"],
            "fitness": counts["fitness"],
            "gate_throttling": counts["gate_throttling"],
            "pre_evaluation_dominant": supply_total >= fitness_total,
        },
        "release_budget": release_budget,
        "supply_quota": supply_quota,
        "progressive_channel": {"quota": progressive_quota, "max_per_day": max_per_day, "progressive_max_per_day": progressive},
        "blocked_targets": sorted(targets),
        "blocked_signatures": sorted(signatures),
        "blocked_candidate_count": blocked_n,
        "retry_candidates": retry_candidates,
        "recommendations": [
            "strengthen_preflight_and_nontrivial_diff_intent" if supply_total >= fitness_total else "diversify_fitness_behavior_targets",
            "do_not_retry_blocked_targets_or_signatures",
            "cap_progressive_channel_at_progressive_max_per_day",
        ],
    }
