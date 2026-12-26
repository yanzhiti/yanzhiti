# -*- coding: utf-8 -*-
"""Usage metering for the market / SOP ecosystem (护城河补强之三: 可计费生态入口).

Each skill / SOP invocation is recorded to ``DATA_ROOT/market_metering.jsonl``.
Records carry ``mode`` ("tool" | "sop") and optional ``outcome`` (success flag)
so a "result-share" billing model can be derived later without re-instrumenting.

This module only *records and aggregates*; no billing/charging happens here.
"""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from enum import Enum
from pathlib import Path


class BillingMode(str, Enum):
    """Commercial billing models for the dual-engine architecture.

    * ``SEAT`` — fixed subscription per seat (deterministic single-agent tasks).
    * ``PER_CALL`` — pay per invocation (deterministic / central-hub tasks).
    * ``RESULT_SHARE`` — revenue/share on successful outcome (Swarm solutions).
    * ``EMERGENCE`` — premium on *emergent* value: multi-agent swarm answers whose
      value came from the **diversity of specialists** that produced them, not
      from any single model. Maps Hayek's market surplus onto a price premium.
    """

    SEAT = "seat"
    PER_CALL = "per_call"
    RESULT_SHARE = "result_share"
    EMERGENCE = "emergence"


def _metering_path() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    root.mkdir(parents=True, exist_ok=True)
    return root / "market_metering.jsonl"


def record_usage(
    skill_slug: str,
    caller_user: str,
    industry: str | None,
    mode: str,
    outcome: bool | None = None,
    billing: str | None = None,
    emergence_score: float | None = None,
) -> None:
    """Append a single usage record.

    Fields:
        mode: "tool" | "sop".
        outcome: True/False/None.
        billing: one of :class:`BillingMode` (e.g. "emergence" for swarm surplus).
        emergence_score: 0..1 diversity of the bidding swarm that produced the
            result — only meaningful when ``billing == "emergence"``.
    """
    row = {
        "ts": time.time(),
        "skill_slug": skill_slug,
        "caller_user": caller_user,
        "industry": industry,
        "mode": mode,           # "tool" | "sop"
        "outcome": outcome,     # True/False/None
        "billing": billing or BillingMode.PER_CALL.value,
        "emergence_score": emergence_score if emergence_score is not None else 0.0,
    }
    with _metering_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def get_metrics() -> dict:
    """Return aggregated view: total, by_skill, by_industry, by_mode, success_rate,
    by_billing (incl. emergence premium volume), avg_emergence."""
    path = _metering_path()
    total = 0
    by_skill: dict[str, int] = defaultdict(int)
    by_industry: dict[str, int] = defaultdict(int)
    by_mode: dict[str, int] = defaultdict(int)
    by_billing: dict[str, int] = defaultdict(int)
    emergence_sum = 0.0
    emergence_n = 0
    outcomes: list[bool] = []

    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            total += 1
            by_skill[rec.get("skill_slug", "?")] += 1
            ind = rec.get("industry") or "(none)"
            by_industry[ind] += 1
            by_mode[rec.get("mode", "?")] += 1
            by_billing[rec.get("billing", BillingMode.PER_CALL.value)] += 1
            e = rec.get("emergence_score") or 0.0
            if e:
                emergence_sum += float(e)
                emergence_n += 1
            if rec.get("outcome") is not None:
                outcomes.append(bool(rec["outcome"]))

    success_rate = (sum(outcomes) / len(outcomes)) if outcomes else 0.0
    avg_emergence = (emergence_sum / emergence_n) if emergence_n else 0.0
    return {
        "total": total,
        "by_skill": dict(by_skill),
        "by_industry": dict(by_industry),
        "by_mode": dict(by_mode),
        "by_billing": dict(by_billing),
        "emergence_volume": emergence_n,
        "avg_emergence": avg_emergence,
        "success_rate": success_rate,
    }
