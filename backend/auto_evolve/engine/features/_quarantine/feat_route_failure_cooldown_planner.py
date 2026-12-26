"""Route failure cooldown planner for experience_router (pure computation)."""
import math

NAME = "route_failure_cooldown_planner"
CAPABILITY = (
    "为体验路由器根据近期路由失败与反馈事件计算通道级冷却窗口和恢复试探配额，"
    "在保留最小探索的前提下抑制连续失败通道并给出可解释的恢复顺序。"
)
CONSUMER = "dual_model_gateway/experience_router.py 的候选通道路由排序与降级决策函数"

_DEFAULTS = {
    "base_cooldown_sec": 60.0,
    "max_cooldown_sec": 600.0,
    "backoff_factor": 2.0,
    "window_sec": 3600.0,
    "success_recovery": True,
    "probe_quota": 1,
}


def _num(value, default):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _policy(policy):
    cfg = dict(_DEFAULTS)
    if isinstance(policy, dict):
        for key in cfg:
            if key in policy:
                cfg[key] = policy[key]
    cfg["base_cooldown_sec"] = max(0.0, _num(cfg["base_cooldown_sec"], 60.0))
    cfg["max_cooldown_sec"] = max(
        cfg["base_cooldown_sec"], _num(cfg["max_cooldown_sec"], 600.0)
    )
    cfg["backoff_factor"] = max(1.0, _num(cfg["backoff_factor"], 2.0))
    cfg["window_sec"] = max(0.0, _num(cfg["window_sec"], 3600.0))
    cfg["success_recovery"] = bool(cfg["success_recovery"])
    cfg["probe_quota"] = max(1, int(_num(cfg["probe_quota"], 1)))
    return cfg


def _is_failure(ev):
    status = str(ev.get("status", ev.get("outcome", ev.get("result", "")))).lower()
    if ev.get("success") is False or ev.get("ok") is False or ev.get("failed") is True:
        return True
    return status in {"fail", "failed", "failure", "error", "timeout", "reject", "rejected"}


def _is_success(ev):
    if _is_failure(ev):
        return False
    status = str(ev.get("status", ev.get("outcome", ev.get("result", "")))).lower()
    return ev.get("success") is True or ev.get("ok") is True or status in {
        "ok", "success", "succeeded", "pass", "passed", "adopted",
    }


def _channel_of(ev):
    for key in ("channel", "candidate", "route", "target"):
        val = ev.get(key)
        if isinstance(val, str) and val:
            return val
    return None


def _ts_of(ev):
    for key in ("ts", "timestamp", "time", "now_ts"):
        if key in ev:
            return _num(ev[key], None)
    return None


def _profile(channel, events, now_ts, cfg):
    recent = [
        (ts, ev) for ts, ev in events
        if ts <= now_ts and now_ts - ts <= cfg["window_sec"]
    ]
    recent.sort(key=lambda item: item[0])
    streak = 0
    last_fail_ts = None
    last_success_ts = None
    last_event_ts = None
    for ts, ev in recent:
        last_event_ts = ts
        if _is_failure(ev):
            streak += 1
            last_fail_ts = ts
        elif _is_success(ev):
            streak = 0
            last_success_ts = ts
    cooldown = 0.0
    if streak > 0 and last_fail_ts is not None:
        raw = cfg["base_cooldown_sec"] * (cfg["backoff_factor"] ** (streak - 1))
        cooldown = min(cfg["max_cooldown_sec"], raw)
    until = (last_fail_ts + cooldown) if last_fail_ts is not None else None
    active = bool(streak > 0 and until is not None and now_ts < until)
    recovered = bool(
        streak == 0 and last_success_ts is not None and last_fail_ts is not None
        and last_success_ts > last_fail_ts
    )
    return {
        "channel": channel,
        "consecutive_failures": streak,
        "cooldown_sec": round(cooldown, 6),
        "cooldown_until": round(until, 6) if until is not None else None,
        "remaining_sec": round(max(0.0, (until or now_ts) - now_ts), 6),
        "in_cooldown": active,
        "recovered_by_success": recovered,
        "last_event_ts": last_event_ts,
        "last_success_ts": last_success_ts,
    }


def _sort_key(profile):
    if not profile["in_cooldown"]:
        group = 0 if profile["consecutive_failures"] == 0 else 1
        return (group, profile["consecutive_failures"], 0.0, profile["channel"])
    return (2, profile["consecutive_failures"], profile["remaining_sec"], profile["channel"])


def run(route_events: list[dict], candidates: list[str], now_ts: float, policy: dict | None = None) -> dict:
    now = _num(now_ts, 0.0)
    cfg = _policy(policy)
    channels = []
    for cand in candidates or []:
        if isinstance(cand, str) and cand and cand not in channels:
            channels.append(cand)
    events_by_ch = {ch: [] for ch in channels}
    for ev in route_events or []:
        if not isinstance(ev, dict):
            continue
        ch = _channel_of(ev)
        ts = _ts_of(ev)
        if ch in events_by_ch and ts is not None:
            events_by_ch[ch].append((ts, ev))
    profiles = {ch: _profile(ch, events_by_ch[ch], now, cfg) for ch in channels}
    available = sorted(
        [p for p in profiles.values() if not p["in_cooldown"]], key=_sort_key
    )
    cooling = sorted(
        [p for p in profiles.values() if p["in_cooldown"]], key=_sort_key
    )
    immediate = [p["channel"] for p in available]
    probes = []
    reasons = {}
    if not immediate and cooling:
        for p in cooling[: cfg["probe_quota"]]:
            probes.append(p["channel"])
            reasons[p["channel"]] = "all_channels_in_cooldown_controlled_probe"
    recovery_order = [p["channel"] for p in available + cooling]
    for p in available:
        reasons[p["channel"]] = (
            "success_recovery_evidence" if p["recovered_by_success"]
            else ("no_recent_failure" if p["consecutive_failures"] == 0 else "cooldown_expired")
        )
    for p in cooling:
        reasons.setdefault(p["channel"], "in_cooldown_suppressed")
    return {
        "immediate_candidates": immediate,
        "primary_sequence": immediate + probes,
        "probe_candidates": probes,
        "probe_reasons": {ch: reasons[ch] for ch in probes},
        "cooling_channels": [p["channel"] for p in cooling],
        "recovery_order": recovery_order,
        "reasons": reasons,
        "profiles": profiles,
        "all_in_cooldown": bool(cooling and not immediate),
        "policy": {
            "base_cooldown_sec": cfg["base_cooldown_sec"],
            "max_cooldown_sec": cfg["max_cooldown_sec"],
            "backoff_factor": cfg["backoff_factor"],
            "window_sec": cfg["window_sec"],
            "probe_quota": cfg["probe_quota"],
        },
    }
