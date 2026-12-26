# -*- coding: utf-8 -*-
"""PreferencePairCollector — P5-1: 偏好对收集器。

从经验库中挖掘 preference pair（成功 vs 失败轨迹），
用于离线优化伪程序的注入文本。

不引入 GPU/训练栈——产出的是结构化偏好对数据，
供 PromptOptimizer 在提示层面做选择。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .schema import ExperienceRecord, TaskOutcome


@dataclass
class PreferencePair:
    """A preference pair: (chosen, rejected) trajectories."""
    task_type: str
    intent: str
    chosen_tools: list[str] = field(default_factory=list)
    rejected_tools: list[str] = field(default_factory=list)
    chosen_params: dict = field(default_factory=dict)
    rejected_params: dict = field(default_factory=dict)
    reason: str = ""


class PreferencePairCollector:
    """P5-1: Collect preference pairs from the experience store."""

    def __init__(self):
        from .store import get_experience_store
        self._store = get_experience_store()

    def collect(self, task_type: str = "", top_k: int = 20) -> list[PreferencePair]:
        """Collect preference pairs for a given task type.

        Matches success/failure records by task_signature and extracts
        the diverging tool choices as preference signals.
        """
        pairs = []
        try:
            # Get all records for this task type
            if task_type:
                successes = self._store.search(
                    intent_summary="",
                    task_type=task_type,
                    top_k=top_k,
                )
            else:
                successes = []

            # Also search without task_type filter
            all_records = self._store.search(
                intent_summary="",
                task_type=task_type or "general",
                top_k=top_k * 2,
            )

            # Group by intent signature
            by_intent: dict[str, list[ExperienceRecord]] = {}
            for r in all_records:
                sig = r.task_signature or r.intent_summary[:64]
                by_intent.setdefault(sig, []).append(r)

            for sig, records in by_intent.items():
                succ = [r for r in records if r.outcome == TaskOutcome.SUCCESS]
                fail = [r for r in records if r.outcome == TaskOutcome.FAILURE]
                if not succ or not fail:
                    continue

                # Compare best success vs worst failure
                best_s = max(succ, key=lambda r: len(r.successful_tool_sequence))
                worst_f = min(fail, key=lambda r: len(r.successful_tool_sequence))

                chosen_tools = list(best_s.successful_tool_sequence)
                rejected_tools = list(worst_f.failed_tools)

                if chosen_tools and rejected_tools:
                    pairs.append(PreferencePair(
                        task_type=best_s.task_type,
                        intent=best_s.intent_summary[:128],
                        chosen_tools=chosen_tools,
                        rejected_tools=rejected_tools,
                        chosen_params=best_s.key_params,
                        rejected_params=worst_f.key_params,
                        reason=f"success had {len(chosen_tools)} tools, "
                               f"failure had {len(rejected_tools)} failed tools",
                    ))
        except Exception:
            pass
        return pairs


# Singleton
_collector: PreferencePairCollector | None = None


def get_preference_pair_collector() -> PreferencePairCollector:
    global _collector
    if _collector is None:
        _collector = PreferencePairCollector()
    return _collector
