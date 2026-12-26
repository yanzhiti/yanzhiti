# -*- coding: utf-8 -*-
"""推理模式学习闭环（借鉴 Ruflow 的 ReasoningBank + neural_train 范式）.

目标（来自调研对比报告"来自 Ruflow —— 工程化编排范式"第 4 条）：
  把分散的 :class:`ExperienceRecord` 中的 *成功推理路径* 抽象为可复用的
  **推理模式（ReasoningPattern）**，形成"经验抽取 -> 模式沉淀 -> 检索复用"
  的闭环，而不是每次都从零重放单条经验。

设计：
  - :class:`ReasoningPattern`：一条可复用的推理模式（触发条件 + 工具序列 +
    关键参数模板 + 置信度 + 复用统计）。
  - :class:`PatternLearner`：
      * ``learn(records)``：从一批成功记录中聚类/抽取模式（按 task_type +
        工具序列签名聚合，统计成功次数与置信度）。
      * ``retrieve(task_type, intent)``：检索可复用模式，注入 agent 上下文。
      * ``record_use(pattern_id, success)``：复用后回写，闭环更新置信度。

与现有 ``ExperienceRetriever`` 互补：retriever 给"单条经验"，pattern_learner
给"跨经验归纳出的通用套路"。两者可在 prompt 中并列注入。
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class ReasoningPattern:
    """一条可复用的推理模式。"""

    pattern_id: str
    task_type: str
    trigger: str               # 触发条件（自然语言）
    tool_sequence: List[str]   # 推荐工具序列
    key_param_template: dict   # 关键参数模板（可含占位符 {topic} 等）
    confidence: float = 0.5    # 0-1，由成功复用率驱动
    support: int = 0           # 支撑该模式的成功记录数
    uses: int = 0
    successes: int = 0
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)

    def to_hint(self) -> str:
        seq = " → ".join(self.tool_sequence)
        kp = ", ".join(f"{k}={{{k}}}" for k in list(self.key_param_template.keys())[:4])
        return (
            f"[模式] 当「{self.trigger}」时，优先走 `{seq}`"
            + (f"（参数 {kp}）" if kp else "")
            + f"  —— 置信度 {self.confidence:.0%}（支撑 {self.support} 次成功）"
        )

    def record_use(self, success: bool) -> None:
        """复用回写：更新置信度（指数滑动平均）。"""
        self.uses += 1
        self.last_used = time.time()
        if success:
            self.successes += 1
        target = self.successes / self.uses if self.uses else 0.0
        self.confidence = 0.7 * self.confidence + 0.3 * target


def _pattern_signature(task_type: str, tool_sequence: List[str]) -> str:
    raw = f"{task_type}|{'->'.join(tool_sequence)}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


class PatternLearner:
    """推理模式学习器 —— 抽取、沉淀、复用。"""

    def __init__(self, min_support: int = 3, min_success_rate: float = 0.8):
        self._patterns: Dict[str, ReasoningPattern] = {}
        self._min_support = min_support          # 至少多少条成功记录才成模式
        self._min_success_rate = min_success_rate

    # ---- 抽取 ----------------------------------------------------------
    def learn(self, records: List[object]) -> int:
        """从经验记录中聚类抽取推理模式。

        Args:
            records: :class:`ExperienceRecord` 列表（来自 experience.store）。

        Returns:
            新生成/更新的模式数量。
        """
        # 按 (task_type, 工具序列) 聚合成功记录
        buckets: Dict[str, List[object]] = {}
        for r in records:
            if getattr(r, "outcome", None) is None:
                continue
            # outcome 可能为枚举或字符串
            outcome_val = r.outcome.value if hasattr(r.outcome, "value") else str(r.outcome)
            if outcome_val != "success":
                continue
            seq = getattr(r, "successful_tool_sequence", None) or []
            if not seq:
                continue
            sig = _pattern_signature(r.task_type, seq)
            buckets.setdefault(sig, []).append(r)

        updated = 0
        for sig, recs in buckets.items():
            if len(recs) < self._min_support:
                continue
            # 已有则合并支撑数
            if sig in self._patterns:
                pat = self._patterns[sig]
                pat.support += len(recs)
                updated += 1
                continue
            first = recs[0]
            trigger = (getattr(first, "intent_summary", "") or first.task_type)[:80]
            key_params = dict(getattr(first, "key_params", {}) or {})
            pat = ReasoningPattern(
                pattern_id=sig,
                task_type=first.task_type,
                trigger=trigger,
                tool_sequence=list(first.successful_tool_sequence),
                key_param_template=key_params,
                support=len(recs),
                confidence=min(1.0, 0.5 + 0.1 * len(recs)),
            )
            self._patterns[sig] = pat
            updated += 1
        if updated:
            logger.info("PatternLearner: %d pattern(s) learned/updated (total=%d)", updated, len(self._patterns))
        return updated

    # ---- 复用 ----------------------------------------------------------
    def retrieve(self, task_type: str, intent: str = "", top_k: int = 3) -> List[ReasoningPattern]:
        """检索可复用模式（按 task_type 匹配 + 置信度排序）。"""
        cands = [p for p in self._patterns.values() if p.task_type == task_type]
        if not cands and intent:
            # 退化为按 trigger 子串匹配
            cands = [p for p in self._patterns.values() if intent[:20] in p.trigger]
        cands.sort(key=lambda p: p.confidence, reverse=True)
        return cands[:top_k]

    def format_hint(self, task_type: str, intent: str = "") -> str:
        """生成可注入 prompt 的模式提示块。"""
        pats = self.retrieve(task_type, intent)
        if not pats:
            return ""
        lines = ["## 可复用推理模式 (Reasoning Patterns)", ""]
        for p in pats:
            lines.append(p.to_hint())
        return "\n".join(lines)

    def record_use(self, pattern_id: str, success: bool) -> None:
        pat = self._patterns.get(pattern_id)
        if pat:
            pat.record_use(success)

    def get_stats(self) -> dict:
        return {
            "pattern_count": len(self._patterns),
            "avg_confidence": (
                sum(p.confidence for p in self._patterns.values()) / len(self._patterns)
                if self._patterns else 0.0
            ),
        }


# 模块级单例（与 experience 体系一致的进程级共享）
_global_learner = PatternLearner()


def get_pattern_learner() -> PatternLearner:
    return _global_learner
