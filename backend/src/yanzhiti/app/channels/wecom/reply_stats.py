# -*- coding: utf-8 -*-
"""Local reply-approval statistics for the WeCom channel.

Privacy-first design (see docs/commercial-kit/06-效果看板MVP-PRD.md):
events live only under ``WORKING_DIR/reply_stats/`` as daily JSONL files.
Nothing leaves the machine. Aggregation reads those files and produces
the five KPIs used by the weekly report and CSV export.
"""

from __future__ import annotations

import csv
import json
import logging
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

KINDS = ("held", "approved", "denied", "send_failed", "card_failed")

NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 8

SECONDS_SAVED_PER_APPROVAL = 90


def _stats_dir() -> Path:
    from yanzhiti.constant import WORKING_DIR

    return Path(WORKING_DIR) / "reply_stats"


def _event_file(day: Optional[datetime] = None) -> Path:
    day = day or datetime.now()
    return _stats_dir() / f"events-{day.strftime('%Y%m%d')}.jsonl"


def record_reply_event(
    kind: str,
    rid: str = "",
    to_handle: str = "",
    text_len: Optional[int] = None,
    reason: Optional[str] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> bool:
    """Append one approval-lifecycle event. Never raises."""
    if kind not in KINDS:
        logger.warning("reply_stats: unknown kind=%s dropped", kind)
        return False
    entry: Dict[str, Any] = {"ts": round(time.time(), 3), "kind": kind, "rid": rid}
    if to_handle:
        entry["to"] = to_handle
    if text_len is not None:
        entry["text_len"] = int(text_len)
    if reason:
        entry["reason"] = reason
    if extra:
        entry.update(extra)
    try:
        path = _event_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return True
    except OSError as exc:
        logger.warning("reply_stats: failed to append %s: %s", kind, exc)
        return False


def _iter_events(days: int) -> Iterable[Dict[str, Any]]:
    root = _stats_dir()
    if not root.exists():
        return
    for offset in range(days):
        day = datetime.now() - timedelta(days=offset)
        path = root / f"events-{day.strftime('%Y%m%d')}.jsonl"
        if not path.is_file():
            continue
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        yield json.loads(line)
                    except json.JSONDecodeError:
                        logger.warning("reply_stats: skipping corrupt line in %s", path)
        except OSError as exc:
            logger.warning("reply_stats: failed to read %s: %s", path, exc)


def _percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, round(pct / 100 * (len(sorted_vals) - 1))))
    return sorted_vals[idx]


def aggregate(days: int = 7) -> Dict[str, Any]:
    """Aggregate the last *days* days of events into report metrics."""
    counts: Counter = Counter()
    reasons: Counter = Counter()
    waits: List[float] = []
    latencies: List[float] = []
    night_drafts = 0
    total_drafts = 0

    for ev in _iter_events(days):
        kind = ev.get("kind")
        counts[kind] += 1
        ts = float(ev.get("ts") or 0)
        hour = datetime.fromtimestamp(ts).hour if ts else datetime.now().hour
        if kind == "held":
            total_drafts += 1
            if hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR:
                night_drafts += 1
            latency = ev.get("latency_ms")
            if isinstance(latency, (int, float)):
                latencies.append(float(latency))
        elif kind == "denied":
            reason = ev.get("reason")
            if reason:
                reasons[str(reason)] += 1
        if kind in ("approved", "denied"):
            wait_min = ev.get("wait_min")
            if isinstance(wait_min, (int, float)):
                waits.append(float(wait_min))

    decided = counts["approved"] + counts["denied"]
    adoption = round(counts["approved"] / decided, 4) if decided else None
    waits.sort()
    latencies.sort()

    return {
        "window_days": days,
        "drafts_held": counts["held"],
        "approved": counts["approved"],
        "denied": counts["denied"],
        "adoption_rate": adoption,
        "blocked": counts["denied"],
        "denial_reasons_top5": dict(reasons.most_common(5)),
        "night_drafts": night_drafts,
        "night_ratio": (
            round(night_drafts / total_drafts, 4) if total_drafts else None
        ),
        "avg_approval_wait_min": (round(sum(waits) / len(waits), 1) if waits else None),
        "first_response_p50_ms": _percentile(latencies, 50),
        "first_response_p90_ms": _percentile(latencies, 90),
        "est_hours_saved": round(
            counts["approved"] * SECONDS_SAVED_PER_APPROVAL / 3600, 2
        ),
        "card_failed": counts["card_failed"],
        "send_failed": counts["send_failed"],
    }


def export_csv(out_path: Path, days: int = 30) -> Path:
    """Write per-day rows for the last *days* days as CSV. Returns path."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    by_day: Dict[str, Dict[str, Any]] = {}
    for ev in _iter_events(days):
        day = datetime.fromtimestamp(float(ev.get("ts") or 0)).strftime("%Y-%m-%d")
        row = by_day.setdefault(
            day,
            {
                "date": day,
                "drafts_held": 0,
                "approved": 0,
                "denied": 0,
                "night_drafts": 0,
                "est_hours_saved": 0.0,
            },
        )
        kind = ev.get("kind")
        if kind == "held":
            row["drafts_held"] += 1
            ts = float(ev.get("ts") or 0)
            hour = datetime.fromtimestamp(ts).hour
            if hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR:
                row["night_drafts"] += 1
        elif kind == "approved":
            row["approved"] += 1
            row["est_hours_saved"] = round(
                row["est_hours_saved"] + SECONDS_SAVED_PER_APPROVAL / 3600, 2
            )
        elif kind == "denied":
            row["denied"] += 1

    fieldnames = [
        "date",
        "drafts_held",
        "approved",
        "denied",
        "night_drafts",
        "est_hours_saved",
    ]
    rows = [by_day[d] for d in sorted(by_day)]
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    return out_path


def render_weekly_markdown(metrics: Dict[str, Any], week_label: str = "") -> str:
    """Render the customer-facing weekly report (commercial-kit/08 copy)."""
    adopted = metrics.get("approved", 0)
    denied = metrics.get("denied", 0)
    rate = metrics.get("adoption_rate")
    rate_txt = f"{rate * 100:.0f}%" if rate is not None else "暂无"
    top_reason = ""
    reasons = metrics.get("denial_reasons_top5") or {}
    if reasons:
        top_reason, _cnt = next(iter(reasons.items()))
    lines = [
        f"📊 【AI员工周报】{week_label}".strip(),
        "",
        f"✅ 拟稿 {metrics.get('drafts_held', 0)} 条，"
        f"批准发送 {adopted} 条（采纳率 {rate_txt}）",
        f"🛡️ 拦截风险回复 {denied} 条",
        f"🌙 夜间草稿覆盖 {metrics.get('night_drafts', 0)} 条",
        f"⏱️ 估算为您节省人工 {metrics.get('est_hours_saved', 0)} 小时（估算值）",
    ]
    if top_reason:
        lines.append(f"📌 本周被拒最多的场景：{top_reason}")
    lines.append("")
    lines.append("—— 衍智体 · 数据生成于您本地设备")
    return "\n".join(lines)


__all__ = [
    "KINDS",
    "record_reply_event",
    "aggregate",
    "export_csv",
    "render_weekly_markdown",
]
