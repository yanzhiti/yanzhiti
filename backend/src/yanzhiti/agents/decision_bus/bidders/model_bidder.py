# -*- coding: utf-8 -*-
"""ModelBidder - 模型选择优化Bidder.

包装现有模块：
- routing_chat_model.py + smart_routing.py
- adaptive_learner.py

竞价维度：
- 价格/质量/延迟
- 历史成功率
- 用户偏好
"""

from __future__ import annotations

import logging

from ..core import Bidder, BidderType, Bid, AuctionOutcome

logger = logging.getLogger(__name__)


class ModelBidder(Bidder):
    """模型选择Bidder — 最高频的优化决策.

    竞价策略：
    - 本地模型：低价 + 低延迟 + 中等质量
    - 云端模型：高价 + 高延迟 + 高质量
    - 根据任务复杂度动态调整
    """

    def __init__(
        self,
        model_name: str = "",
        is_local: bool = True,
        base_price: float = 0.001,
        quality_score: float = 0.7,
        avg_latency_ms: float = 500.0,
    ):
        self._model_name = model_name
        self._is_local = is_local
        self._base_price = base_price
        self._quality_score = quality_score
        self._avg_latency_ms = avg_latency_ms
        self._success_count = 0
        self._failure_count = 0

    @property
    def bidder_id(self) -> str:
        return f"model_bidder:{self._model_name}"

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def is_local(self) -> bool:
        return self._is_local

    async def bid(self, context: dict) -> Bid:
        """提交模型竞价."""
        # 根据任务复杂度调整价格
        task_complexity = context.get("task_complexity", 0.5)

        # 简单任务 → 本地模型优势（低价）
        # 复杂任务 → 云端模型优势（高质量）
        if self._is_local:
            adjusted_price = self._base_price * (1.0 - task_complexity * 0.5)
            adjusted_quality = self._quality_score * (0.5 + task_complexity * 0.3)
        else:
            adjusted_price = self._base_price * (0.5 + task_complexity * 1.5)
            adjusted_quality = self._quality_score * (0.7 + task_complexity * 0.3)

        # 根据历史成功率调整
        total = self._success_count + self._failure_count
        success_rate = self._success_count / total if total > 0 else 0.5
        confidence = min(1.0, 0.3 + success_rate * 0.7)

        return Bid(
            bidder_id=self.bidder_id,
            bidder_type=BidderType.OPTIMIZER,
            amount=adjusted_price,
            confidence=confidence,
            estimated_quality=adjusted_quality,
            reason=f"{'local' if self._is_local else 'cloud'} model, price=${adjusted_price:.4f}, quality={adjusted_quality:.0%}",
            metadata={
                "model_name": self._model_name,
                "is_local": self._is_local,
                "avg_latency_ms": self._avg_latency_ms,
            },
        )

    async def execute(self, context: dict) -> Any:
        """执行模型调用 — 实际由RoutingChatModel处理."""
        # 这里只返回选择信息，实际调用由外层处理
        return {
            "selected_model": self._model_name,
            "is_local": self._is_local,
        }

    async def feedback(self, outcome: AuctionOutcome) -> None:
        """根据拍卖结果自适应学习."""
        if outcome.winner_id == self.bidder_id:
            self._success_count += 1
        else:
            self._failure_count += 1
