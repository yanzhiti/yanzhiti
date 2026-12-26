# -*- coding: utf-8 -*-
"""CognitiveTrio高级特性.

组件:
  - CognitiveMemory: 短期/长期/工作记忆三层
  - CognitiveFeedbackLoop: 高惊讶→调整阈值→重新分析
  - SurpriseAccumulator: 惊讶趋势追踪+持续高惊讶检测
  - CognitiveState: 完整认知状态(可序列化)
  - CognitiveMetrics: 认知性能度量
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# CognitiveMemory 认知记忆三层
# ---------------------------------------------------------------------------
class CognitiveMemory:
    """三层认知记忆：短期/长期/工作.

    - 短期记忆: 最近N帧，溢出丢弃最旧
    - 长期记忆: 整合后的模式，容量更大
    - 工作记忆: 当前任务上下文(key-value)
    """

    def __init__(
        self,
        short_term_size: int = 100,
        long_term_size: int = 1000,
    ) -> None:
        self.short_term_size = short_term_size
        self.long_term_size = long_term_size
        self._short_term: List[Dict[str, Any]] = []
        self._long_term: List[Dict[str, Any]] = []
        self._working: Dict[str, Any] = {}

    @property
    def short_term(self) -> List[Dict[str, Any]]:
        return self._short_term

    @property
    def long_term(self) -> List[Dict[str, Any]]:
        return self._long_term

    def store_short_term(self, frame: Dict[str, Any]) -> None:
        """存储到短期记忆."""
        self._short_term.append(dict(frame))
        if len(self._short_term) > self.short_term_size:
            self._short_term = self._short_term[-self.short_term_size:]

    def consolidate(self) -> None:
        """从短期记忆整合到长期记忆，然后清空短期."""
        self._long_term.extend(self._short_term)
        if len(self._long_term) > self.long_term_size:
            self._long_term = self._long_term[-self.long_term_size:]
        self._short_term.clear()

    def set_working(self, key: str, value: Any) -> None:
        """设置工作记忆."""
        self._working[key] = value

    def get_working(self, key: str) -> Optional[Any]:
        """获取工作记忆."""
        return self._working.get(key)


# ---------------------------------------------------------------------------
# CognitiveFeedbackLoop 认知反馈循环
# ---------------------------------------------------------------------------
@dataclass
class _AdjustmentRecord:
    """阈值调整记录."""
    old_threshold: float
    new_threshold: float
    surprise_value: float


class CognitiveFeedbackLoop:
    """认知反馈循环：高惊讶→降低阈值(更敏感)→重新分析.

    当惊讶度超过阈值时，降低阈值使系统更敏感；
    阈值不低于min_threshold，避免过度敏感。
    """

    def __init__(
        self,
        surprise_threshold: float = 0.5,
        adjustment_factor: float = 0.1,
        min_threshold: float = 0.01,
    ) -> None:
        self.surprise_threshold = surprise_threshold
        self.adjustment_factor = adjustment_factor
        self.min_threshold = min_threshold
        self._adjustment_history: List[_AdjustmentRecord] = []

    def process_surprise(self, surprise: float) -> bool:
        """处理惊讶度，超过阈值则调整.

        Returns:
            True if threshold was adjusted.
        """
        if surprise < self.surprise_threshold:
            return False

        old = self.surprise_threshold
        # 降低阈值→更敏感
        new_threshold = max(
            self.min_threshold,
            self.surprise_threshold - self.adjustment_factor,
        )
        self.surprise_threshold = new_threshold
        self._adjustment_history.append(
            _AdjustmentRecord(
                old_threshold=old,
                new_threshold=new_threshold,
                surprise_value=surprise,
            )
        )
        return True

    def get_adjustment_history(self) -> List[_AdjustmentRecord]:
        """获取调整历史."""
        return list(self._adjustment_history)


# ---------------------------------------------------------------------------
# SurpriseAccumulator 惊讶趋势追踪
# ---------------------------------------------------------------------------
class SurpriseAccumulator:
    """惊讶趋势追踪+持续高惊讶检测.

    使用滑动窗口记录最近N次惊讶度，
    当窗口内平均惊讶度超过sustained_threshold时判定为持续高惊讶。
    """

    def __init__(
        self,
        window_size: int = 10,
        sustained_threshold: float = 0.6,
    ) -> None:
        self.window_size = window_size
        self.sustained_threshold = sustained_threshold
        self._history: deque[float] = deque(maxlen=window_size)

    @property
    def history(self) -> List[float]:
        return list(self._history)

    def record(self, surprise: float) -> None:
        """记录一次惊讶度."""
        self._history.append(surprise)

    def average_surprise(self) -> float:
        """计算窗口内平均惊讶度."""
        if not self._history:
            return 0.0
        return sum(self._history) / len(self._history)

    def is_sustained_high(self) -> bool:
        """检测是否持续高惊讶(窗口内所有值>=sustained_threshold)."""
        if not self._history:
            return False
        return all(s >= self.sustained_threshold for s in self._history)


# ---------------------------------------------------------------------------
# CognitiveState 完整认知状态
# ---------------------------------------------------------------------------
@dataclass
class CognitiveState:
    """完整认知状态快照 — 可序列化/反序列化."""

    frames_observed: int
    surprise_threshold: float
    tracked_keys: List[str]
    current_surprise: float
    total_reflections: int

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典."""
        return {
            "frames_observed": self.frames_observed,
            "surprise_threshold": self.surprise_threshold,
            "tracked_keys": list(self.tracked_keys),
            "current_surprise": self.current_surprise,
            "total_reflections": self.total_reflections,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> CognitiveState:
        """从字典反序列化."""
        return cls(
            frames_observed=data["frames_observed"],
            surprise_threshold=data["surprise_threshold"],
            tracked_keys=list(data["tracked_keys"]),
            current_surprise=data["current_surprise"],
            total_reflections=data["total_reflections"],
        )


# ---------------------------------------------------------------------------
# CognitiveMetrics 认知性能度量
# ---------------------------------------------------------------------------
class CognitiveMetrics:
    """认知性能度量 — 帧处理/惊讶触发/反思计数."""

    def __init__(self) -> None:
        self.frames_processed: int = 0
        self.surprise_triggers: int = 0
        self.total_reflections: int = 0

    def record_frame(self) -> None:
        """记录帧处理."""
        self.frames_processed += 1

    def record_surprise_trigger(self) -> None:
        """记录惊讶触发."""
        self.surprise_triggers += 1

    def record_reflection(self) -> None:
        """记录反思."""
        self.total_reflections += 1

    def summary(self) -> Dict[str, Any]:
        """输出度量摘要."""
        return {
            "frames_processed": self.frames_processed,
            "surprise_triggers": self.surprise_triggers,
            "total_reflections": self.total_reflections,
        }