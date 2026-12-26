# -*- coding: utf-8 -*-
"""种子能力：从真实归档提炼门拒画像（供新功能提案器消费）。"""
from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Any, Dict, List

NAME = "rejection_digest"
CAPABILITY = "统计最近 N 条归档的机器门拒原因分布与采纳率，输出可操作的新功能线索"


def run(archive_path: str = "", window: int = 120) -> Dict[str, Any]:
    path = Path(archive_path) if archive_path else (
        Path(__file__).resolve().parents[1] / "data" / "evolution_archive.jsonl"
    )
    rows: List[dict] = []
    if path.is_file():
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except Exception:  # noqa: BLE001
                    continue
    recent = rows[-max(1, int(window)):]
    reasons: collections.Counter = collections.Counter()
    adopted = 0
    for r in recent:
        if r.get("adopted"):
            adopted += 1
        reason = str((r.get("validation_result") or {}).get("machine_reason") or "")
        if reason:
            reasons[reason] += 1
    return {
        "window": len(recent),
        "adopted": adopted,
        "adopt_rate": round(adopted / max(1, len(recent)), 4),
        "top_reasons": reasons.most_common(6),
    }
