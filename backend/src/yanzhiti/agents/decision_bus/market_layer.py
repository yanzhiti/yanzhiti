# -*- coding: utf-8 -*-
"""MarketLayer - 优化性决策层.

核心原则：
- Vickrey拍卖 — 价低者胜，付第二价
- 延迟预算 <1ms（排序+选优）
- 拍卖策略可插拔（AuctionStrategy接口）

包装的现有模块：
- routing_chat_model.py + smart_routing.py
- tool_slim.py + ToolRegistry
- memory_manager.py (MDRM)
- skills_hub.py + skills_manager.py
- context_manager.py + context_compaction.py
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod

from .core import Bidder, BidderType, Bid, AuctionOutcome

logger = logging.getLogger(__name__)


class AuctionStrategy(ABC):
    """拍卖策略接口 — 可插拔.

    默认Vickrey，可替换为Dutch/English等.
    """

    @abstractmethod
    async def run(self, bids: list[Bid]) -> Optional[AuctionOutcome]:
        """执行拍卖，返回结果."""
        ...


class VickreyAuction(AuctionStrategy):
    """Vickrey拍卖（第二价密封拍卖）.

    - 价低者胜（amount最小）
    - 付第二价（second_price）
    - 鼓励真实出价
    """

    async def run(self, bids: list[Bid]) -> Optional[AuctionOutcome]:
        if not bids:
            return None

        if len(bids) == 1:
            bid = bids[0]
            return AuctionOutcome(
                winner_id=bid.bidder_id,
                winner_bid=bid,
                second_price=bid.amount,  # 只有一个bidder，付自己的价
                all_bids=bids,
            )

        # 按amount升序排列（价低者胜）
        sorted_bids = sorted(bids, key=lambda b: b.amount)
        winner = sorted_bids[0]
        second_price = sorted_bids[1].amount

        return AuctionOutcome(
            winner_id=winner.bidder_id,
            winner_bid=winner,
            second_price=second_price,
            all_bids=bids,
        )


class MarketLayer:
    """市场层 — 优化性决策.

    执行逻辑：
    1. 收集所有OptimizerBidder的报价
    2. 通过AuctionStrategy选优
    3. Winner执行任务
    """

    def __init__(self, auction_strategy: Optional[AuctionStrategy] = None,
                 bid_timeout: float = 5.0, execute_timeout: float = 30.0):
        self._bidders: list[Bidder] = []
        self._auction_strategy = auction_strategy or VickreyAuction()
        self._bid_timeout = bid_timeout
        self._execute_timeout = execute_timeout

    def register(self, bidder: Bidder) -> None:
        """注册OptimizerBidder."""
        if bidder.bidder_type != BidderType.OPTIMIZER:
            raise TypeError(f"MarketLayer only accepts OPTIMIZER bidders, got {bidder.bidder_type}")
        self._bidders.append(bidder)

    async def auction(self, context: dict) -> Optional[AuctionOutcome]:
        """执行拍卖 — 收集报价 + 选优."""
        if not self._bidders:
            return None

        # 收集所有bidder的报价
        bids = []
        for bidder in self._bidders:
            try:
                bid = await asyncio.wait_for(bidder.bid(context), timeout=self._bid_timeout)
                if bid and bid.confidence >= 0:
                    bids.append(bid)
            except asyncio.TimeoutError:
                logger.warning("MarketLayer: bidder [%s] bid timed out (%.1fs)", bidder.bidder_id, self._bid_timeout)
            except Exception as e:
                logger.warning("MarketLayer: bidder [%s] bid failed: %s", bidder.bidder_id, e)

        if not bids:
            return None

        # 通过拍卖策略选优
        outcome = await self._auction_strategy.run(bids)

        if outcome:
            logger.info(
                "MarketLayer: auction won by [%s] @ %.4f (second_price=%.4f, %d bidders)",
                outcome.winner_id,
                outcome.winner_bid.amount,
                outcome.second_price,
                len(bids),
            )

        return outcome

    @property
    def bidders(self) -> list[Bidder]:
        return list(self._bidders)

    def get_bidder(self, bidder_id: str) -> Optional[Bidder]:
        """通过bidder_id查找bidder."""
        for bidder in self._bidders:
            if bidder.bidder_id == bidder_id:
                return bidder
        return None
