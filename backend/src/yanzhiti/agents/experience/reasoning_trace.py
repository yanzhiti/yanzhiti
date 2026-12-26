# -*- coding: utf-8 -*-
"""结构化隐藏推理链回写 —— 启发自"心理演算 / 隐藏计算"实验。

核心思想：LLM 表面只输出结论，但内部做了多步推理。把"隐藏推理链"显式记录并
回写到经验库，可以让自进化闭环区分"蒙对的"与"真推理对的"，提升 graded reward
与蒸馏质量（呼应 XINGZIERAI 的 G5 graded reward / G7 touch / G8 物化）。

本模块作为 ExperienceCollector 的可选增强层：
* 在工具调用前/后记录 agent 的中间推理片段（由 react_agent 在合适时机喂入）；
* 任务结束时把这些片段汇总进 ExperienceRecord（新增 ``reasoning_trace`` 字段）；
* 蒸馏 playbook 时，把"有效推理链"作为额外教学材料写入。

零依赖、默认关闭（``YANZHITI_REASONING_TRACE_ENABLED=1``）。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from ...constant import EnvVarLoader

logger = logging.getLogger(__name__)


@dataclass
class ReasoningStep:
    """一次中间推理片段。"""

    phase: str            # "plan" / "hypothesis" / "evaluate" / "revise"
    text: str             # 推理片段（截断）
    outcome_correct: Optional[bool] = None  # 事后是否验证为正确（用于区分蒙对）


@dataclass
class ReasoningTrace:
    """一次任务运行的隐藏推理链。"""

    steps: list[ReasoningStep] = field(default_factory=list)

    def add(self, phase: str, text: str, *, outcome_correct: Optional[bool] = None) -> None:
        self.steps.append(
            ReasoningStep(phase=phase, text=text[:1000], outcome_correct=outcome_correct)
        )

    def to_list(self) -> list[dict]:
        return [
            {
                "phase": s.phase,
                "text": s.text,
                "outcome_correct": s.outcome_correct,
            }
            for s in self.steps
        ]

    def as_teaching_text(self) -> str:
        """导出为可写入 playbook 的教学推理链。"""
        if not self.steps:
            return ""
        lines = ["# 推理链（来自成功运行的中间思考）"]
        for s in self.steps:
            mark = "" if s.outcome_correct is None else ("✓" if s.outcome_correct else "✗")
            lines.append(f"- [{s.phase}{(' ' + mark) if mark else ''}] {s.text}")
        return "\n".join(lines)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_REASONING_TRACE_ENABLED", False)


__all__ = [
    "ReasoningStep",
    "ReasoningTrace",
    "enabled",
]
