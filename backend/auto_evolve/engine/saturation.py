# -*- coding: utf-8 -*-
"""饱和检测器（SaturationDetector）。

监控 RSI 改进幅度，当连续 N 轮改进幅度低于阈值时触发"进化方向转换"。

核心设计：
- 滑动窗口记录最近 N 轮改进幅度
- 连续低改进达到阈值 → 判定该方向已饱和
- 建议新的进化方向（从预设池中选未尝试的）
- 趋势判断：rising / flat / declining

no_raise：计算异常不影响主循环。
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from .store import utc_now_iso

logger = logging.getLogger("yzt.engine.saturation")


@dataclass
class ImprovementRecord:
    """一轮 RSI 的改进记录。"""

    round: int
    improvement_score: float        # 改进幅度（如负样本率下降百分比）
    direction: str                 # 改进方向
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "round": self.round,
            "improvement_score": self.improvement_score,
            "direction": self.direction,
            "ts": self.ts,
        }


# 预设进化方向池
_EVOLUTION_DIRECTIONS = [
    "tool_robustness",       # 工具鲁棒性
    "skill_quality",         # 技能质量
    "prompt_optimization",   # Prompt 优化
    "memory_efficiency",     # 记忆效率
    "routing_accuracy",     # 路由准确性
    "error_recovery",        # 错误恢复
    "context_compression",   # 上下文压缩
    "multi_agent_coord",     # 多 Agent 协调
]


class SaturationDetector:
    """饱和检测器：监控改进幅度，检测是否已饱和。

    当连续 N 轮改进幅度低于阈值时，触发"进化方向转换"。
    """

    def __init__(
        self,
        window_size: int = 10,
        threshold: float = 0.02,
        consecutive_low: int = 5,
    ) -> None:
        """
        参数：
            window_size: 观察窗口大小
            threshold: 改进幅度低于此值视为"低改进"
            consecutive_low: 连续多少轮低改进后触发饱和
        """
        self.window_size = window_size
        self.threshold = threshold
        self.consecutive_low = consecutive_low
        self._history: deque[ImprovementRecord] = deque(maxlen=window_size)
        self._consecutive_low_count = 0
        self._current_direction = "default"
        self._saturated = False

    @property
    def current_direction(self) -> str:
        return self._current_direction

    @property
    def is_saturated(self) -> bool:
        return self._saturated

    def record(
        self,
        improvement_score: float,
        direction: str = "",
    ) -> dict[str, Any]:
        """记录一轮改进。返回饱和状态。"""
        if not direction:
            direction = self._current_direction

        rec = ImprovementRecord(
            round=len(self._history) + 1,
            improvement_score=improvement_score,
            direction=direction,
        )
        self._history.append(rec)

        if improvement_score < self.threshold:
            self._consecutive_low_count += 1
        else:
            self._consecutive_low_count = 0
            self._saturated = False  # 有改进则解除饱和

        if self._consecutive_low_count >= self.consecutive_low:
            self._saturated = True
            logger.warning(
                "RSI 改进饱和检测触发: 连续 %d 轮低改进 (< %.3f)，"
                "方向 '%s' 建议转换",
                self._consecutive_low_count,
                self.threshold,
                direction,
            )

        return {
            "saturated": self._saturated,
            "current_direction": direction,
            "consecutive_low": self._consecutive_low_count,
            "avg_improvement": self._avg_improvement(),
            "trend": self._trend(),
            "total_records": len(self._history),
            "ts": utc_now_iso(),
        }

    def _avg_improvement(self) -> float:
        if not self._history:
            return 0.0
        return sum(r.improvement_score for r in self._history) / len(self._history)

    def _trend(self) -> str:
        """改进趋势：rising / flat / declining / unknown。"""
        if len(self._history) < 3:
            return "unknown"
        recent = list(self._history)[-3:]
        if recent[-1].improvement_score > recent[0].improvement_score * 1.1:
            return "rising"
        if recent[-1].improvement_score < recent[0].improvement_score * 0.9:
            return "declining"
        return "flat"

    def suggest_new_direction(self) -> str:
        """建议新的进化方向（从未尝试的方向中选）。"""
        directions_tried = {r.direction for r in self._history}
        for d in _EVOLUTION_DIRECTIONS:
            if d not in directions_tried:
                return d
        return "explore_new"

    def reset(self, new_direction: str = "") -> None:
        """重置检测器（切换方向后调用）。"""
        self._consecutive_low_count = 0
        self._saturated = False
        self._history.clear()
        if new_direction:
            self._current_direction = new_direction

    def history(self) -> list[dict[str, Any]]:
        """返回历史记录。"""
        return [r.to_dict() for r in self._history]

    def summary(self) -> dict[str, Any]:
        """饱和检测器摘要。"""
        return {
            "saturated": self._saturated,
            "current_direction": self._current_direction,
            "consecutive_low": self._consecutive_low_count,
            "threshold": self.threshold,
            "window_size": self.window_size,
            "avg_improvement": round(self._avg_improvement(), 4),
            "trend": self._trend(),
            "total_records": len(self._history),
            "suggested_next": self.suggest_new_direction() if self._saturated else "",
        }
