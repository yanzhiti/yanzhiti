# -*- coding: utf-8 -*-
"""CommunicationBidder - 通信资源拍卖Bidder.

驱动来源：R1 AAAI 2026 DALA — 通信带宽拍卖
核心发现：培养"战略性沉默"，7基准SOTA
应用场景：多Agent协作时，分配发言权/通信带宽

竞价维度：
- 发言优先级 — 谁先说
- 通信带宽 — 说多少
- 信息价值 — 说什么
"""

from __future__ import annotations

import logging

from ..core import Bidder, BidderType, Bid, AuctionOutcome

logger = logging.getLogger(__name__)


class CommunicationBidder(Bidder):
    """通信资源Bidder — 分配发言权.

    在多Agent协作场景中，不是所有Agent都需要同时发言。
    CommunicationBidder通过拍卖决定谁有发言权，减少冗余通信。
    """

    def __init__(
        self,
        agent_id: str = "",
        relevance_score: float = 0.5,
        information_novelty: float = 0.5,
    ):
        self._agent_id = agent_id
        self._relevance_score = relevance_score
        self._information_novelty = information_novelty

    @property
    def bidder_id(self) -> str:
        return f"comm_bidder:{self._agent_id}"

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.OPTIMIZER

    async def bid(self, context: dict) -> Bid:
        """提交通信竞价 — 信息价值越高，出价越低（越应该发言）."""
        # 信息价值 = 相关性 × 新颖度
        info_value = self._relevance_score * self._information_novelty
        # 出价 = 1 - 信息价值（信息价值高→出价低→更容易赢）
        price = max(0.001, 1.0 - info_value)

        return Bid(
            bidder_id=self.bidder_id,
            bidder_type=BidderType.OPTIMIZER,
            amount=price,
            confidence=info_value,
            estimated_quality=info_value,
            reason=f"relevance={self._relevance_score:.2f}, novelty={self._information_novelty:.2f}",
            metadata={
                "agent_id": self._agent_id,
                "info_value": info_value,
            },
        )

    async def execute(self, context: dict) -> Any:
        """执行通信 — 获得发言权的Agent发言."""
        return {
            "agent_id": self._agent_id,
            "action": "speak",
            "info_value": self._relevance_score * self._information_novelty,
        }

    async def feedback(self, outcome: AuctionOutcome) -> None:
        """根据拍卖结果调整通信策略."""
        pass
