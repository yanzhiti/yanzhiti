# -*- coding: utf-8 -*-
"""真心跳 / 飞轮活性检测（SPEC-S0-M3）。

识破「看门狗刷时间戳伪造心跳」：心跳必须绑定 round 进度。
- stale   ：最新心跳时间戳距 now 超过 max_stale_sec（进程真死了）
- stalled ：心跳时间很新但 round 长时间不变（伪造心跳 / 卡死）
- healthy ：既不 stale 也不 stalled

遵循 no_raise 约定。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Liveness:
    stale: bool
    stalled: bool
    healthy: bool


def build_heartbeat(
    now: float, round_no: int, archive_count: int, phase: str
) -> dict[str, Any]:
    """构造绑定轮次进度的心跳（单一 schema）。"""
    return {
        "ts": now,
        "round": round_no,
        "archive_count": archive_count,
        "phase": phase,
    }


def heartbeat_liveness(
    heartbeats: list[dict[str, Any]],
    now: float,
    max_stale_sec: float = 1800.0,
    min_round_progress: int = 3,
) -> Liveness:
    """依据时间戳新鲜度 + 轮次进展判定飞轮活性。"""
    try:
        items = [h for h in (heartbeats or []) if isinstance(h, dict)]
        if not items:
            return Liveness(stale=True, stalled=True, healthy=False)
        latest_ts = max(float(h.get("ts", 0) or 0) for h in items)
        stale = (now - latest_ts) > max_stale_sec
        rounds = [int(h.get("round", 0) or 0) for h in items]
        progress = max(rounds) - min(rounds)
        stalled = progress < min_round_progress
        return Liveness(
            stale=stale, stalled=stalled, healthy=(not stale and not stalled)
        )
    except Exception:  # noqa: BLE001 — no_raise
        return Liveness(stale=True, stalled=True, healthy=False)
