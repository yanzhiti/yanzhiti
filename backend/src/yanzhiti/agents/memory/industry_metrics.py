# -*- coding: utf-8 -*-
"""Industry flywheel metrics (hit rate + SOP uplift) for frontend display."""

from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from pathlib import Path


def _metrics_path() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    root.mkdir(parents=True, exist_ok=True)
    return root / "industry_metrics.jsonl"


def record_industry_hit(industry: str, hit: bool) -> None:
    """Append a retrieval hit record: {ts, industry, hit}."""
    row = {"ts": time.time(), "industry": industry, "hit": bool(hit)}
    with _metrics_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def record_sop_uplift(industry: str, uplift: float) -> None:
    """Append an SOP success-rate uplift record (ts, industry, uplift)."""
    row = {"ts": time.time(), "industry": industry, "uplift": float(uplift)}
    with _metrics_path().open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def get_industry_metrics() -> dict:
    """Return per-industry hit_rate and avg uplift summary."""
    path = _metrics_path()
    hits = defaultdict(lambda: [0, 0])          # industry -> [hit, total]
    uplifts = defaultdict(list)                 # industry -> [uplift, ...]
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            ind = rec.get("industry")
            if ind is None:
                continue
            if "hit" in rec:
                hits[ind][1] += 1
                if rec["hit"]:
                    hits[ind][0] += 1
            if "uplift" in rec:
                uplifts[ind].append(float(rec["uplift"]))

    out: dict = {}
    industries = set(hits) | set(uplifts)
    for ind in sorted(industries):
        h_total = hits[ind][1]
        h_hit = hits[ind][0]
        out[ind] = {
            "hit_rate": (h_hit / h_total) if h_total else 0.0,
            "hit_total": h_total,
            "uplift": (sum(uplifts[ind]) / len(uplifts[ind])) if uplifts[ind] else 0.0,
        }
    return out
