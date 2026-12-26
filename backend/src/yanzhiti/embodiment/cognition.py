# -*- coding: utf-8 -*-
"""System 3 — cognition layer for the embodied agent.

Three capabilities built on top of scene memory (System 1 reflexes) and
VLM description (System 2 perception):

1. **Expectation** (预测): time-conditioned model of "what the camera
   usually sees at this hour".  Learned locally from every successful
   ``look_and_remember`` description; no VLM cost.

2. **Surprise** (惊讶度): predictive-coding style mismatch between the
   latest observation and the expectation, scored 0-10 by a plain-text
   LLM comparison.  High surprise is what deserves attention.

3. **Reflection** (反思): periodic pattern mining over recent memories
   producing ``insight`` records ("工作日傍晚厨房常有人"), which the
   agent can recall later like any other memory.

All LLM calls degrade honestly: without a configured provider the
functions report ``available=False`` / raise :class:`DescribeError`
instead of inventing results.
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from json_repair import loads as _repair_loads

from yanzhiti.constant import WORKING_DIR

from .describe import DescribeError
from . import scene_memory

logger = logging.getLogger(__name__)

__all__ = [
    "set_cognition_dir",
    "learn_expectation",
    "expected_now",
    "compute_surprise",
    "reflect",
    "list_insights",
    "cognition_stats",
]

_MAX_PER_BUCKET = 30
_MIN_SAMPLES = 2
_OVERRIDE_DIR: Optional[Path] = None


def set_cognition_dir(path: Optional[Path]) -> None:
    """Point cognition storage at *path* (tests); None restores default."""
    global _OVERRIDE_DIR  # pylint: disable=global-statement
    _OVERRIDE_DIR = Path(path) if path else None
    if path:
        path.mkdir(parents=True, exist_ok=True)


def _base_dir() -> Path:
    return _OVERRIDE_DIR or (Path(WORKING_DIR) / "embodiment")


def _expectations_path() -> Path:
    return _base_dir() / "expectations.json"


def _read_expectations() -> Dict[str, List[Dict[str, Any]]]:
    p = _expectations_path()
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data.get("buckets"), dict):
                return data["buckets"]
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug("expectations corrupt, starting fresh: %s", exc)
    return {}


def _write_expectations(buckets: Dict[str, List[Dict[str, Any]]]) -> None:
    p = _expectations_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps({"buckets": buckets}, ensure_ascii=False),
        encoding="utf-8",
    )


# ── 1. Expectation ───────────────────────────────────────────────────────


def learn_expectation(description: str, ts: Optional[float] = None) -> bool:
    """Feed one observed scene description into the time-of-day model."""
    desc = (description or "").strip()
    if not desc:
        return False
    ts = ts if ts is not None else time.time()
    hour = str(datetime.fromtimestamp(ts).hour)
    buckets = _read_expectations()
    bucket = buckets.setdefault(hour, [])
    bucket.append({"ts": ts, "desc": desc})
    del bucket[:-_MAX_PER_BUCKET]
    _write_expectations(buckets)
    return True


def expected_now(ts: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """What the camera *usually* sees around this hour (or None).

    Requires at least ``_MIN_SAMPLES`` observations in the hour bucket;
    returns the most frequent description (ties → most recent).
    """
    ts = ts if ts is not None else time.time()
    hour = str(datetime.fromtimestamp(ts).hour)
    samples = _read_expectations().get(hour, [])
    if len(samples) < _MIN_SAMPLES:
        return None
    counts = Counter(s["desc"] for s in samples)
    top_count = max(counts.values())
    winners = [d for d, c in counts.items() if c == top_count]
    expected = winners[-1]  # tie → newest insertion order wins
    return {
        "hour": int(hour),
        "description": expected,
        "samples": len(samples),
        "frequency": round(top_count / len(samples), 2),
    }


# ── 2. Surprise ──────────────────────────────────────────────────────────

_SURPRISE_PROMPT = (
    "你是预测编码评估器。正常情况下这个时间摄像头里通常是：{expected}\n"
    "刚刚观察到的画面是：{observed}\n"
    '只输出 JSON：{{"surprise": 0到10的整数, '
    '"reason": "一句话中文说明差异"}}\n'
    "0=完全符合预期，10=完全出乎意料。"
)


async def compute_surprise(
    observed: str,
    ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Score how surprising *observed* is versus the learned expectation.

    Returns ``{"available": bool, ...}``.  When unavailable the dict says
    why (no expectation yet / no LLM) instead of fabricating a score.
    """
    observed = (observed or "").strip()
    exp = expected_now(ts)
    if exp is None:
        return {"available": False, "reason": "该时段还没有足够的观察形成预期"}
    if not observed:
        return {"available": False, "reason": "没有可比较的观察描述"}

    from .describe import chat_text

    try:
        raw = await chat_text(
            _SURPRISE_PROMPT.format(
                expected=exp["description"],
                observed=observed,
            ),
            max_tokens=400,
            timeout=120.0,
        )
        parsed = _repair_loads(raw)
        if isinstance(parsed, dict) and "surprise" in parsed:
            score = max(0, min(10, int(parsed.get("surprise", 0))))
            return {
                "available": True,
                "score": score,
                "reason": str(parsed.get("reason", "")),
                "expected": exp["description"],
            }
    except DescribeError as e:
        return {"available": False, "reason": f"LLM 不可用: {e}"}
    except (ValueError, TypeError):
        pass
    # Non-JSON answer → honest fallback with a coarse heuristic
    return {
        "available": True,
        "score": 5,
        "reason": f"模型未按 JSON 回复，粗略记为中等惊讶：{raw[:80]}",
        "expected": exp["description"],
    }


# ── 3. Reflection ────────────────────────────────────────────────────────

_REFLECT_PROMPT = (
    "以下是一个家庭/办公摄像头在最近 {hours} 小时记录的时间线"
    "（JSON 行，每行含 kind/description/ts）:\n{timeline}\n\n"
    "请从中提炼最多 5 条模式级洞察（重复出现的行为、周期规律、值得注意的异常），"
    '只输出 JSON 数组：[{{"title": "短标题", '
    '"detail": "一两句中文说明", "confidence": 0到1的小数}}]。'
    "没有可提炼的就输出 []。"
)


async def reflect(
    hours: float = 24.0,
    max_records: int = 80,
) -> Dict[str, Any]:
    """Mine recent memories into ``insight`` records via the LLM.

    Honest degradation: raises :class:`DescribeError` when the LLM is
    unavailable; returns ``{"ok": True, "insights": [...]}`` otherwise.
    """
    from .describe import chat_text

    now = time.time()
    since = now - hours * 3600.0
    rows = [
        r
        for r in scene_memory.list_records(limit=max_records)
        if r.get("ts", 0) >= since and r.get("description")
    ]
    if not rows:
        return {"ok": True, "insights": [], "note": "窗口内没有带描述的记忆"}

    timeline = "\n".join(
        json.dumps(
            {
                "kind": r.get("kind"),
                "description": r.get("description"),
                "ts": datetime.fromtimestamp(r["ts"]).strftime("%m-%d %H:%M"),
            },
            ensure_ascii=False,
        )
        for r in rows
    )
    raw = await chat_text(
        _REFLECT_PROMPT.format(hours=int(hours), timeline=timeline),
        max_tokens=900,
        timeout=180.0,
    )
    parsed = _repair_loads(raw)
    insights: List[Dict[str, Any]] = []
    if isinstance(parsed, list):
        for item in parsed[:5]:
            if isinstance(item, dict) and item.get("title"):
                insights.append(item)
    elif isinstance(parsed, dict) and isinstance(parsed.get("insights"), list):
        for item in parsed["insights"][:5]:
            if isinstance(item, dict) and item.get("title"):
                insights.append(item)

    stored = []
    for ins in insights:
        rec = scene_memory.append_record(
            kind="insight",
            description=str(ins.get("detail", "")),
            extra={
                "title": str(ins.get("title", ""))[:100],
                "confidence": float(ins.get("confidence", 0.5)),
                "source_window_hours": float(hours),
            },
        )
        stored.append(rec)
    return {"ok": True, "count": len(stored), "insights": stored}


def list_insights(limit: int = 10) -> List[Dict[str, Any]]:
    """Newest-first insight records."""
    return scene_memory.list_records(kind="insight", limit=limit)


def cognition_stats() -> Dict[str, Any]:
    """Cheap summary for status endpoints."""
    buckets = _read_expectations()
    total = sum(len(v) for v in buckets.values())
    exp = expected_now()
    return {
        "buckets": len(buckets),
        "observations": total,
        "expectation_ready": exp is not None,
        "insights": len(list_insights(limit=500)),
    }
