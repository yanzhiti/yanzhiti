# -*- coding: utf-8 -*-
"""好奇心驱动 — 内在动机奖励系统。

核心理念：不是被动等待外部任务，而是主动探索"未知"。
两种内在奖励信号：
1. 预测误差奖励：系统预测错了→值得探索（那里有新知识）
2. 信息增益奖励：探索能减少不确定性→值得做（那里有信息量）

关键组件：
1. PredictionErrorReward: 预测误差奖励——预测错了=有新知识
2. InformationGainReward: 信息增益奖励——减少不确定性=有价值
3. CuriosityScheduler: 好奇心调度器——决定探索什么
4. IntrinsicMotivation: 内在动机系统——综合奖励+调度

灵感来源：
- Intrinsic Motivation(2025): 内在动机驱动探索
- Curiosity-Driven Exploration(2025): 好奇心驱动
- Empowerment Maximization(2026): 赋权最大化
- Active Inference(2026): 主动推断

向后兼容：IntrinsicMotivation为可选组件，不影响现有模块。
"""
from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.intrinsic_motivation")


# ─── 数据类 ──────────────────────────────────────────────────


@dataclass
class PredictionRecord:
    """预测记录。"""
    target_id: str           # 预测目标ID
    prediction: str          # 系统预测
    actual: Optional[str]    # 实际结果
    confidence: float        # 预测置信度
    error: float = 0.0       # 预测误差
    reward: float = 0.0      # 预测误差奖励
    ts: str = field(default_factory=utc_now_iso)


@dataclass
class ExplorationTarget:
    """探索目标。"""
    target_id: str
    domain: str
    description: str
    uncertainty: float       # 当前不确定性 [0, 1]
    predicted_gain: float    # 预测信息增益
    intrinsic_reward: float  # 综合内在奖励
    priority: float = 0.0    # 调度优先级
    explored: bool = False
    ts: str = field(default_factory=utc_now_iso)


@dataclass
class MotivationReport:
    """内在动机报告。"""
    total_predictions: int = 0
    total_errors: int = 0
    avg_prediction_error: float = 0.0
    total_explorations: int = 0
    high_curiosity_domains: List[str] = field(default_factory=list)
    curiosity_trend: str = "stable"  # increasing/stable/decreasing
    empowerment_score: float = 0.0   # 赋权分数


# ─── PredictionErrorReward ───────────────────────────────────


class PredictionErrorReward:
    """预测误差奖励——预测错了=有新知识=值得探索。

    核心公式：
    reward = |prediction - actual| * surprise_factor
    surprise_factor = -log(confidence)  # 越自信越错=越惊讶
    """

    def __init__(self, error_decay: float = 0.95):
        self._error_decay = error_decay
        self._predictions: List[PredictionRecord] = []
        self._domain_error_rates: Dict[str, List[float]] = defaultdict(list)

    def record_prediction(
        self, target_id: str, prediction: str, confidence: float,
        domain: str = "general",
    ) -> PredictionRecord:
        """记录一个预测（尚未验证）。"""
        record = PredictionRecord(
            target_id=target_id,
            prediction=prediction,
            actual=None,
            confidence=confidence,
        )
        self._predictions.append(record)
        return record

    def update_with_actual(
        self, target_id: str, actual: str, domain: str = "general",
    ) -> PredictionRecord:
        """用实际结果更新预测，计算奖励。"""
        # 找到最近的未验证预测
        record = None
        for p in reversed(self._predictions):
            if p.target_id == target_id and p.actual is None:
                record = p
                break

        if record is None:
            # 创建新记录
            record = PredictionRecord(
                target_id=target_id, prediction="", actual=actual,
                confidence=0.5,
            )
            self._predictions.append(record)
        else:
            record.actual = actual

        # 计算预测误差
        error = self._compute_error(record.prediction, actual)
        record.error = error

        # 计算奖励：误差 * 惊讶度
        surprise = -math.log(max(record.confidence, 0.01))
        record.reward = error * surprise

        # 记录领域误差率
        self._domain_error_rates[domain].append(error)

        return record

    def get_domain_curiosity(self, domain: str) -> float:
        """获取某领域的好奇心值（误差率越高=越好奇）。"""
        errors = self._domain_error_rates.get(domain, [])
        if not errors:
            return 0.5  # 未知领域=中等好奇心
        # 近期误差的加权平均（近期权重更高）
        recent = errors[-10:]
        return sum(recent) / max(len(recent), 1)

    def _compute_error(self, prediction: str, actual: str) -> float:
        """计算预测误差。"""
        if not prediction or not actual:
            return 0.5

        # 简单的字面相似度
        pred_words = set(prediction.lower().split())
        actual_words = set(actual.lower().split())

        if not pred_words or not actual_words:
            return 0.5

        intersection = pred_words & actual_words
        union = pred_words | actual_words
        similarity = len(intersection) / max(len(union), 1)

        return 1.0 - similarity  # 误差 = 1 - 相似度


# ─── InformationGainReward ───────────────────────────────────


class InformationGainReward:
    """信息增益奖励——减少不确定性=有价值。

    核心公式：
    gain = H(before) - H(after)
    H = -Σ p*log(p)  # 熵
    """

    def __init__(self):
        self._entropy_history: Dict[str, List[float]] = defaultdict(list)
        self._gain_history: List[Tuple[str, float]] = []

    def record_entropy(self, domain: str, entropy: float) -> None:
        """记录某领域的当前熵。"""
        self._entropy_history[domain].append(entropy)

    def compute_gain(self, domain: str) -> float:
        """计算最近一次探索的信息增益。"""
        history = self._entropy_history.get(domain, [])
        if len(history) < 2:
            return 0.0

        # gain = H(before) - H(after)
        gain = history[-2] - history[-1]
        gain = max(gain, 0.0)  # 信息增益不为负

        self._gain_history.append((domain, gain))
        return gain

    def get_domain_gain(self, domain: str) -> float:
        """获取某领域的累计信息增益。"""
        return sum(g for d, g in self._gain_history if d == domain)

    def estimate_potential_gain(self, domain: str) -> float:
        """估计某领域的潜在信息增益（当前熵越高=潜力越大）。"""
        history = self._entropy_history.get(domain, [])
        if not history:
            return 1.0  # 未知领域=高潜力

        current_entropy = history[-1]
        # 潜在增益 ≈ 当前熵（最多能减少到0）
        return current_entropy

    @staticmethod
    def compute_entropy(probabilities: List[float]) -> float:
        """计算熵。"""
        entropy = 0.0
        for p in probabilities:
            if p > 0:
                entropy -= p * math.log2(p)
        return entropy


# ─── CuriosityScheduler ──────────────────────────────────────


class CuriosityScheduler:
    """好奇心调度器——决定探索什么。

    综合预测误差奖励和信息增益奖励，计算每个探索目标的优先级。
    优先级 = α * prediction_error_reward + β * information_gain + γ * novelty
    """

    def __init__(
        self,
        alpha: float = 0.4,   # 预测误差权重
        beta: float = 0.4,    # 信息增益权重
        gamma: float = 0.2,   # 新颖度权重
    ):
        self.alpha = alpha
        self.beta = beta
        self.gamma = gamma
        self._targets: Dict[str, ExplorationTarget] = {}
        self._explored_count: Dict[str, int] = defaultdict(int)
        self._counter = 0

    def add_target(
        self, domain: str, description: str,
        uncertainty: float = 0.5, predicted_gain: float = 0.5,
    ) -> ExplorationTarget:
        """添加探索目标。"""
        self._counter += 1
        target = ExplorationTarget(
            target_id=f"explore-{self._counter:04d}",
            domain=domain,
            description=description,
            uncertainty=uncertainty,
            predicted_gain=predicted_gain,
            intrinsic_reward=0.0,
        )
        self._targets[target.target_id] = target
        return target

    def compute_priorities(
        self,
        error_reward: PredictionErrorReward,
        gain_reward: InformationGainReward,
    ) -> List[ExplorationTarget]:
        """计算所有探索目标的优先级。"""
        for target in self._targets.values():
            if target.explored:
                continue

            # 预测误差奖励
            domain_curiosity = error_reward.get_domain_curiosity(target.domain)

            # 信息增益奖励
            potential_gain = gain_reward.estimate_potential_gain(target.domain)

            # 新颖度：探索次数越少越新颖
            novelty = 1.0 / (1.0 + self._explored_count.get(target.domain, 0))

            # 综合优先级
            target.intrinsic_reward = (
                self.alpha * domain_curiosity +
                self.beta * potential_gain +
                self.gamma * novelty
            )
            target.priority = target.intrinsic_reward * target.uncertainty

        # 按优先级排序
        unexplored = [t for t in self._targets.values() if not t.explored]
        unexplored.sort(key=lambda t: t.priority, reverse=True)
        return unexplored

    def mark_explored(self, target_id: str) -> None:
        """标记目标已探索。"""
        if target_id in self._targets:
            target = self._targets[target_id]
            target.explored = True
            self._explored_count[target.domain] += 1

    def get_next_target(
        self,
        error_reward: PredictionErrorReward,
        gain_reward: InformationGainReward,
    ) -> Optional[ExplorationTarget]:
        """获取下一个最高优先级的探索目标。"""
        prioritized = self.compute_priorities(error_reward, gain_reward)
        return prioritized[0] if prioritized else None


# ─── IntrinsicMotivation ────────────────────────────────────


class IntrinsicMotivation:
    """内在动机系统——综合预测误差+信息增益+好奇心调度。

    使用方式：
    1. 系统做预测 → record_prediction()
    2. 获得实际结果 → update_with_actual() → 获得内在奖励
    3. 调度器决定下一步探索什么 → get_next_exploration()
    4. 探索后记录熵变化 → record_entropy_change()
    5. 循环

    与RSI Loop集成：
    - 内在奖励作为RSI的额外奖励信号
    - 探索目标作为DiscoveryLoop的假设来源
    """

    def __init__(
        self,
        llm_client: Any = None,
        data_dir: Optional[str] = None,
        alpha: float = 0.4,
        beta: float = 0.4,
        gamma: float = 0.2,
    ):
        self.error_reward = PredictionErrorReward()
        self.gain_reward = InformationGainReward()
        self.scheduler = CuriosityScheduler(alpha=alpha, beta=beta, gamma=gamma)
        self.llm_client = llm_client
        self._total_explorations: int = 0

        # 持久化
        try:
            from .config import engine_config
            cfg = engine_config()
            base = data_dir or cfg.data_dir
            self._store = JsonlStore(
                __import__("os").path.join(base, "intrinsic_motivation.jsonl")
            )
        except Exception:
            self._store = None

    def record_prediction(
        self, target_id: str, prediction: str, confidence: float,
        domain: str = "general",
    ) -> PredictionRecord:
        """记录系统预测。"""
        return self.error_reward.record_prediction(
            target_id, prediction, confidence, domain,
        )

    def update_with_actual(
        self, target_id: str, actual: str, domain: str = "general",
    ) -> Tuple[PredictionRecord, float]:
        """用实际结果更新预测，返回(记录, 内在奖励)。"""
        record = self.error_reward.update_with_actual(target_id, actual, domain)
        reward = record.reward

        logger.info(
            "内在动机: 预测误差奖励 target=%s error=%.2f reward=%.2f",
            target_id, record.error, reward,
        )

        return record, reward

    def add_exploration_target(
        self, domain: str, description: str,
        uncertainty: float = 0.5, predicted_gain: float = 0.5,
    ) -> ExplorationTarget:
        """添加探索目标。"""
        return self.scheduler.add_target(domain, description, uncertainty, predicted_gain)

    def get_next_exploration(self) -> Optional[ExplorationTarget]:
        """获取下一个探索目标（按内在奖励优先级排序）。"""
        return self.scheduler.get_next_target(self.error_reward, self.gain_reward)

    def record_entropy_change(
        self, domain: str, entropy_before: float, entropy_after: float,
    ) -> float:
        """记录探索后的熵变化，返回信息增益。"""
        self.gain_reward.record_entropy(domain, entropy_before)
        self.gain_reward.record_entropy(domain, entropy_after)
        gain = self.gain_reward.compute_gain(domain)

        self._total_explorations += 1

        logger.info(
            "内在动机: 信息增益 domain=%s gain=%.3f (H: %.2f→%.2f)",
            domain, gain, entropy_before, entropy_after,
        )

        return gain

    def generate_curiosity_hypothesis(self) -> Optional[str]:
        """基于好奇心生成探索假设（供DiscoveryLoop使用）。"""
        target = self.get_next_exploration()
        if target is None:
            return None

        # 标记为已探索
        self.scheduler.mark_explored(target.target_id)

        hypothesis = (
            f"探索{target.domain}领域中'{target.description}'的未知区域，"
            f"当前不确定性={target.uncertainty:.2f}，"
            f"预测信息增益={target.predicted_gain:.2f}，"
            f"内在奖励={target.intrinsic_reward:.2f}"
        )

        logger.info("好奇心驱动假设: %s", hypothesis)
        return hypothesis

    def get_report(self) -> MotivationReport:
        """生成内在动机报告。"""
        # 高好奇心领域
        domain_curiosities = {}
        for domain in set(
            list(self.error_reward._domain_error_rates.keys())
        ):
            domain_curiosities[domain] = self.error_reward.get_domain_curiosity(domain)

        high_curiosity = sorted(
            domain_curiosities.items(), key=lambda x: x[1], reverse=True
        )[:5]
        high_curiosity_domains = [d for d, _ in high_curiosity]

        # 好奇心趋势
        total_errors = sum(
            1 for p in self.error_reward._predictions if p.error > 0.3
        )
        total = max(len(self.error_reward._predictions), 1)
        recent_error_rate = total_errors / total

        if recent_error_rate > 0.5:
            trend = "increasing"
        elif recent_error_rate < 0.3:
            trend = "decreasing"
        else:
            trend = "stable"

        # 赋权分数：可探索领域数 * 平均信息增益
        domains_with_gain = set(d for d, _ in self.gain_reward._gain_history)
        avg_gain = (
            sum(g for _, g in self.gain_reward._gain_history) / max(len(self.gain_reward._gain_history), 1)
        )
        empowerment = len(domains_with_gain) * avg_gain

        return MotivationReport(
            total_predictions=len(self.error_reward._predictions),
            total_errors=total_errors,
            avg_prediction_error=recent_error_rate,
            total_explorations=self._total_explorations,
            high_curiosity_domains=high_curiosity_domains,
            curiosity_trend=trend,
            empowerment_score=round(empowerment, 3),
        )