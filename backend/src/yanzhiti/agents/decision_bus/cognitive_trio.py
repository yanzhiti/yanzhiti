# -*- coding: utf-8 -*-
"""护城河2 三层认知架构 — System1帧差+System2 VLM推理+System3预测/惊讶/反思

三层认知架构(Kahneman双系统+元认知层)：
- System1: 快思维，帧差感知，检测环境变化
- System2: 慢思维，VLM推理，深度分析帧差严重性
- System3: 元认知，预测/惊讶/反思，驱动自适应学习
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import statistics


# ── AnalysisResult 分析结果 ──────────────────────────────────────────

@dataclass
class AnalysisResult:
    """System2分析结果"""
    severity: str  # low / medium / high / critical
    summary: str = ""
    recommendations: List[str] = field(default_factory=list)


# ── System1 帧差感知 ─────────────────────────────────────────────────

class System1:
    """System1快思维——帧差感知

    检测环境状态变化(帧差)，为System2提供分析输入。
    类似人类视觉系统的帧差检测——只关注变化，忽略静态。
    """

    def __init__(self, max_frames: int = 100) -> None:
        self._frames: List[Dict[str, Any]] = []
        self._max_frames = max_frames

    @property
    def frames(self) -> List[Dict[str, Any]]:
        return self._frames

    def observe(self, frame: Dict[str, Any]) -> None:
        self._frames.append(dict(frame))
        if len(self._frames) > self._max_frames:
            self._frames = self._frames[-self._max_frames:]

    def compute_diff(self) -> Dict[str, Any]:
        """计算最新帧与前一帧的差异"""
        if len(self._frames) < 2:
            return {}
        prev = self._frames[-2]
        curr = self._frames[-1]
        diff: Dict[str, Any] = {}
        all_keys = set(prev.keys()) | set(curr.keys())
        for key in all_keys:
            if key not in prev:
                diff[key] = {"status": "new", "value": curr[key]}
            elif key not in curr:
                diff[key] = {"status": "removed", "value": prev[key]}
            else:
                old_val = prev[key]
                new_val = curr[key]
                if isinstance(old_val, (int, float)) and isinstance(new_val, (int, float)):
                    change = new_val - old_val
                    if change != 0:
                        diff[key] = {"change": change, "old": old_val, "new": new_val}
                elif old_val != new_val:
                    diff[key] = {"old": old_val, "new": new_val}
        return diff


# ── System2 VLM推理 ──────────────────────────────────────────────────

class System2:
    """System2慢思维——VLM推理

    深度分析帧差，评估变化严重性，生成建议。
    阈值体系：小变化→low, 中变化→medium, 大变化→high, 剧变→critical
    """

    # 严重性阈值(变化量占原值的百分比)
    _SEVERITY_THRESHOLDS = {
        "low": 0.1,       # <10% change
        "medium": 0.3,    # 10-30% change
        "high": 0.6,      # 30-60% change
        # >60% → critical
    }

    def analyze(self, diff: Dict[str, Any]) -> AnalysisResult:
        """分析帧差，返回严重性评估"""
        if not diff:
            return AnalysisResult(severity="low", summary="No changes detected")

        max_severity = "low"
        summaries: List[str] = []
        recommendations: List[str] = []

        for key, change_info in diff.items():
            if isinstance(change_info, dict) and "change" in change_info:
                old = change_info.get("old", 0)
                change = abs(change_info["change"])
                if old != 0:
                    ratio = change / abs(old)
                else:
                    ratio = 1.0 if change > 0 else 0.0

                severity = self._classify_severity(ratio)
                if self._severity_rank(severity) > self._severity_rank(max_severity):
                    max_severity = severity

                summaries.append(f"{key}: {change_info['old']}→{change_info['new']} ({severity})")

                if severity in ("high", "critical"):
                    recommendations.append(f"investigate_{key}")
                    recommendations.append(f"mitigate_{key}_change")

            elif isinstance(change_info, dict) and change_info.get("status") == "new":
                summaries.append(f"{key}: new field ({change_info.get('value')})")
                recommendations.append(f"assess_new_{key}")
            elif isinstance(change_info, dict) and change_info.get("status") == "removed":
                summaries.append(f"{key}: field removed")
                recommendations.append(f"verify_{key}_removal")

        summary = "; ".join(summaries) if summaries else "Changes detected"
        return AnalysisResult(
            severity=max_severity,
            summary=summary,
            recommendations=recommendations,
        )

    def _classify_severity(self, ratio: float) -> str:
        if ratio >= self._SEVERITY_THRESHOLDS["high"]:
            return "critical"
        elif ratio >= self._SEVERITY_THRESHOLDS.get("medium", 0.3):
            return "high"
        elif ratio >= self._SEVERITY_THRESHOLDS.get("low", 0.1):
            return "medium"
        return "low"

    @staticmethod
    def _severity_rank(severity: str) -> int:
        return {"low": 0, "medium": 1, "high": 2, "critical": 3}.get(severity, 0)


# ── System3 预测/惊讶/反思 ──────────────────────────────────────────

class System3:
    """System3元认知——预测/惊讶/反思

    基于历史观测构建简单统计模型，预测下一帧，计算惊讶度，
    高惊讶触发反思，驱动自适应学习。
    """

    def __init__(self, surprise_threshold: float = 0.5, history_size: int = 100) -> None:
        self._history: Dict[str, List[float]] = {}
        self._surprise_threshold = surprise_threshold
        self._history_size = history_size
        self._observation_count = 0

    def learn(self, observation: Dict[str, Any]) -> None:
        """从观测中学习统计模型"""
        self._observation_count += 1
        for key, value in observation.items():
            if isinstance(value, (int, float)):
                if key not in self._history:
                    self._history[key] = []
                self._history[key].append(float(value))
                if len(self._history[key]) > self._history_size:
                    self._history[key] = self._history[key][-self._history_size:]

    def predict(self, key: str) -> Optional[float]:
        """预测下一帧的值(基于线性趋势)"""
        values = self._history.get(key, [])
        if len(values) < 2:
            return values[-1] if values else None
        # 简单线性趋势：最近N个值的平均变化
        n = min(5, len(values))
        recent = values[-n:]
        if len(recent) < 2:
            return recent[-1]
        avg_delta = (recent[-1] - recent[0]) / (len(recent) - 1)
        return recent[-1] + avg_delta

    def compute_surprise(self, observation: Dict[str, Any]) -> float:
        """计算惊讶度(0-1)——观测与预测的偏离程度"""
        total_surprise = 0.0
        count = 0
        for key, value in observation.items():
            if not isinstance(value, (int, float)):
                continue
            predicted = self.predict(key)
            if predicted is None:
                continue
            values = self._history.get(key, [])
            if len(values) < 2:
                continue
            std = statistics.stdev(values) if len(values) >= 2 else 1.0
            if std == 0:
                std = 1.0  # 避免除零
            z_score = abs(float(value) - predicted) / std
            # 将z-score映射到[0,1]惊讶度
            surprise = min(1.0, z_score / 3.0)  # 3σ = max surprise
            total_surprise += surprise
            count += 1
        return total_surprise / count if count > 0 else 0.0

    def should_reflect(self, surprise: float) -> bool:
        """惊讶度是否超过阈值，触发反思"""
        return surprise >= self._surprise_threshold

    def reflect(self) -> Dict[str, Any]:
        """生成反思报告"""
        predictions: Dict[str, Optional[float]] = {}
        for key in self._history:
            predictions[key] = self.predict(key)
        return {
            "observations": self._observation_count,
            "predictions": predictions,
            "tracked_keys": list(self._history.keys()),
            "surprise_threshold": self._surprise_threshold,
        }


# ── CognitiveTrio 三层整合 ──────────────────────────────────────────

class CognitiveTrio:
    """三层认知架构整合——System1→System2→System3闭环

    System1感知帧差 → System2分析严重性 → System3预测/惊讶/反思
    高惊讶触发反思，驱动自适应学习闭环。
    """

    def __init__(self, surprise_threshold: float = 0.5) -> None:
        self._s1 = System1()
        self._s2 = System2()
        self._s3 = System3(surprise_threshold=surprise_threshold)

    def observe(self, frame: Dict[str, Any]) -> None:
        """观察环境帧——同时喂入System1和System3"""
        self._s1.observe(frame)
        self._s3.learn(frame)

    def analyze(self) -> AnalysisResult:
        """System2分析最新帧差"""
        diff = self._s1.compute_diff()
        return self._s2.analyze(diff)

    def compute_surprise(self) -> float:
        """System3计算最新帧的惊讶度"""
        if len(self._s1.frames) == 0:
            return 0.0
        latest = self._s1.frames[-1]
        return self._s3.compute_surprise(latest)

    def reflect(self) -> Dict[str, Any]:
        """System3反思"""
        return self._s3.reflect()

    def snapshot(self) -> Dict[str, Any]:
        """快照当前状态"""
        return {
            "frames_observed": len(self._s1.frames),
            "surprise_threshold": self._s3._surprise_threshold,
            "tracked_keys": list(self._s3._history.keys()),
            "observation_count": self._s3._observation_count,
        }