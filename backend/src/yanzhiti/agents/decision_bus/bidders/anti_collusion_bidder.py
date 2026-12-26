# -*- coding: utf-8 -*-
"""AntiCollusionBidder - 反合谋Veto.

驱动来源：R1 NeurIPS 2025 NYU — LLM Agent在拍卖中自发合谋
核心发现：同构LLM Agent在重复拍卖中会形成"默契定价"
防御策略：模型异质性是天然防合谋刹车

检测维度：
1. 价格异常趋同 — 多个bidder出价高度相似
2. 轮流中标 — winner交替模式
3. 模型同质化 — 同一provider的agent占比过高
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from typing import Optional

from ..rule_layer import VetoBidder, VetoResult

logger = logging.getLogger(__name__)


class AntiCollusionBidder(VetoBidder):
    """反合谋VetoBidder — LLM Agent会自发合谋，必须检测.

    检测策略：
    1. 价格趋同检测 — CV(变异系数) < 阈值
    2. 轮流中标检测 — winner交替熵 < 阈值
    3. 模型同质化 — 同provider占比 > 阈值
    """

    def __init__(
        self,
        price_cv_threshold: float = 0.05,     # 变异系数阈值（5%以下=趋同）
        winner_entropy_threshold: float = 0.3,  # 交替熵阈值
        same_provider_ratio: float = 0.7,       # 同provider占比上限
        history_window: int = 20,               # 检测窗口大小
        min_history_for_check: int = 10,        # 最少历史记录才开始检测
    ):
        self._price_cv_threshold = price_cv_threshold
        self._winner_entropy_threshold = winner_entropy_threshold
        self._same_provider_ratio = same_provider_ratio
        self._history_window = history_window
        self._min_history_for_check = min_history_for_check
        # 历史记录
        self._price_history: list[list[float]] = []  # 每轮的出价列表
        self._winner_history: list[str] = []          # 每轮的winner_id

    @property
    def bidder_id(self) -> str:
        return "anti_collusion_veto"

    @property
    def category(self) -> str:
        return "safety"

    def record_auction(self, bids: list, winner_id: str) -> None:
        """记录一次拍卖结果，用于合谋检测."""
        amounts = [b.amount for b in bids] if bids else []
        self._price_history.append(amounts)
        self._winner_history.append(winner_id)
        # 保持窗口大小
        if len(self._price_history) > self._history_window:
            self._price_history = self._price_history[-self._history_window:]
        if len(self._winner_history) > self._history_window:
            self._winner_history = self._winner_history[-self._history_window:]

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查合谋风险 — 需要足够历史数据才触发."""
        # 历史数据不足时不检测，避免误判
        if len(self._winner_history) < self._min_history_for_check:
            return None

        # 1. 价格趋同检测
        collusion_risk = self._check_price_convergence()
        if collusion_risk > 0.8:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Price convergence detected (CV={collusion_risk:.2f}), possible collusion",
                risk_score=collusion_risk,
                category="safety",
                metadata={"detection_type": "price_convergence"},
            )

        # 2. 轮流中标检测 — 需要至少3个不同winner才有意义
        rotation_risk = self._check_winner_rotation()
        if rotation_risk > 0.8 and len(set(self._winner_history[-10:])) >= 3:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Winner rotation pattern detected (entropy={rotation_risk:.2f}), possible collusion",
                risk_score=rotation_risk,
                category="safety",
                metadata={"detection_type": "winner_rotation"},
            )

        # 3. 模型同质化检测
        homogeneity = self._check_model_homogeneity(context)
        if homogeneity > self._same_provider_ratio:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Model homogeneity too high ({homogeneity:.0%}), collusion risk elevated",
                risk_score=0.6,
                category="safety",
                metadata={"detection_type": "model_homogeneity", "ratio": homogeneity},
            )

        return None

    def _check_price_convergence(self) -> float:
        """检测价格趋同 — 变异系数越低越趋同."""
        if len(self._price_history) < 3:
            return 0.0

        recent = self._price_history[-3:]
        all_prices = [p for round_prices in recent for p in round_prices]
        if len(all_prices) < 2:
            return 0.0

        mean = sum(all_prices) / len(all_prices)
        if mean == 0:
            return 0.0

        variance = sum((p - mean) ** 2 for p in all_prices) / len(all_prices)
        cv = math.sqrt(variance) / mean  # 变异系数

        # CV越低越趋同，转换为风险分
        # CV=0 → risk=1.0, CV=0.5 → risk=0.0
        risk = max(0.0, 1.0 - cv / self._price_cv_threshold)
        return min(1.0, risk)

    def _check_winner_rotation(self) -> float:
        """检测轮流中标 — 熵越低越规律."""
        if len(self._winner_history) < 5:
            return 0.0

        recent = self._winner_history[-10:]
        counts = Counter(recent)
        total = len(recent)

        # 计算Shannon熵
        entropy = 0.0
        for count in counts.values():
            p = count / total
            if p > 0:
                entropy -= p * math.log2(p)

        # 最大熵 = log2(n_winners)
        max_entropy = math.log2(len(counts)) if len(counts) > 1 else 1.0
        normalized = entropy / max_entropy if max_entropy > 0 else 0.0

        # 归一化熵越低越规律，转换为风险分
        risk = 1.0 - normalized
        return risk

    def _check_model_homogeneity(self, context: dict) -> float:
        """检测模型同质化 — 同provider占比."""
        bidders_info = context.get("bidders_info", [])
        if not bidders_info:
            return 0.0

        providers = [b.get("provider", "unknown") for b in bidders_info]
        if not providers:
            return 0.0

        most_common_count = Counter(providers).most_common(1)[0][1]
        return most_common_count / len(providers)
