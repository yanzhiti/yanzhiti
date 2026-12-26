# -*- coding: utf-8 -*-
"""误差前沿定位（P3）。

FRONTIERSD 的核心：把「已掌握前缀」与「未掌握后缀」切开，教学只发生在
前沿；随着能力内化，前沿后移、指导率下降。本项目没有轨迹级 RL，但可以从
archive 的真实失败记录里提取等价信号：

- 前沿目标：最近窗口里被门拒绝/执行失败最多的 (target, 失败门)；
- 指导需求率：失败动作数 / 全部动作数，应当随进化推进而下降。

这两个量都来自生产 archive，不是合成数据。消费者：
- rsi_loop._propose：把前沿目标注入提议提示，聚焦卡点；
- orchestrator：把指导需求率写进 dashboard 过程指标。
"""
from __future__ import annotations

import json
import os
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable

DEFAULT_WINDOW = 60
_FAILURE_MARKERS = ("失败", "被拒绝", "未达成", "error", "traceback")
_JSON_ERROR_RECORDS: list[dict[str, Any]] = []


@dataclass
class FrontierSignal:
    target: str
    failure_gate: str
    failures: int
    window: int

    def text(self) -> str:
        return f"{self.target}（{self.failure_gate}，{self.failures}/{self.window} 次失败）"


def _repo_data_dir() -> str:
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "auto_evolve", "engine", "data",
    )


def _json_error_record(text: str, exc: BaseException) -> dict[str, Any]:
    s = text.strip(); is_json = isinstance(exc, json.JSONDecodeError)
    kind = "markdown_fence" if s.startswith("```") else "truncated" if is_json and ("Unterminated" in exc.msg or exc.pos >= len(s)) else "syntax_error"
    return {"error_kind": kind, "lineno": exc.lineno if is_json else None, "colno": exc.colno if is_json else None, "pos": exc.pos if is_json else None}


def _iter_recent_archive(window: int) -> Iterable[dict[str, Any]]:
    _JSON_ERROR_RECORDS.clear()
    path = os.path.join(_repo_data_dir(), "evolution_archive.jsonl")
    if not os.path.exists(path):
        return []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()
    except OSError:
        return []
    out: list[dict[str, Any]] = []
    for line in lines[-window * 4:]:
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, TypeError) as exc:
            _JSON_ERROR_RECORDS.append(_json_error_record(line, exc))
            continue
        out.append(d)
        if len(out) >= window:
            break
    return out


def _gate_of(result: str) -> str:
    import re
    match = re.search(r"\[([A-Z][A-Z0-9_-]+)\]", str(result or ""))
    if match:
        return match.group(1)
    for needle, label in (("导师删除", "导师删除硬门"), ("红线", "红线拦截"),
                          ("复杂度", "复杂度门"), ("失败", "执行失败")):
        if needle in str(result or ""):
            return label
    return "其他"


def compute_frontier(window: int = DEFAULT_WINDOW) -> FrontierSignal | None:
    """从最近真实归档定位卡点；无失败记录时返回 None。"""
    entries = _iter_recent_archive(window)
    failures: Counter[tuple[str, str]] = Counter()
    total_actions = 0
    for entry in entries:
        actions = (entry.get("proposal") or {}).get("evolution_actions") or []
        for action in actions:
            if not isinstance(action, dict):
                continue
            total_actions += 1
            result = str(action.get("result", "") or "")
            if any(m in result for m in _FAILURE_MARKERS):
                target = str(action.get("target", "") or "unknown")
                failures[(target, _gate_of(result))] += 1
    if not failures or total_actions == 0:
        return None
    (target, gate), count = failures.most_common(1)[0]
    return FrontierSignal(target, gate, count, total_actions)


def compute_guidance_rate(window: int = DEFAULT_WINDOW) -> float:
    """指导需求率 = 失败动作 / 全部动作，越低说明能力越内化。"""
    entries = _iter_recent_archive(window)
    failed = 0
    total = 0
    for entry in entries:
        actions = (entry.get("proposal") or {}).get("evolution_actions") or []
        for action in actions:
            if not isinstance(action, dict):
                continue
            total += 1
            result = str(action.get("result", "") or "")
            if any(m in result for m in _FAILURE_MARKERS):
                failed += 1
    return round(failed / total, 4) if total else 0.0


def format_frontier_hint(window: int = DEFAULT_WINDOW) -> str:
    """渲染成提议提示；无卡点时返回空串。"""
    frontier = compute_frontier(window)
    if frontier is None:
        return ""
    rate = compute_guidance_rate(window)
    return (
        f"当前误差前沿：{frontier.text()}；近期指导需求率 {rate:.1%}。"
        "优先针对该卡点提出不重复的可执行方案；若该路径已被反复否决，换目标。"
    )


def stats(window: int = DEFAULT_WINDOW) -> dict[str, Any]:
    frontier = compute_frontier(window)
    return {
        "frontier": {
            "target": frontier.target,
            "gate": frontier.failure_gate,
            "failures": frontier.failures,
        } if frontier else None,
        "guidance_rate": compute_guidance_rate(window),
        "window": window,
    }