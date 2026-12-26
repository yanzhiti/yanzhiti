# -*- coding: utf-8 -*-
"""RuleLayer - 确定性决策层.

核心原则：
- 安全规则不能被"出价高"绕过
- 任一VetoBidder拒绝 = 整体拒绝
- 延迟预算 <0.1ms（纯规则匹配）

包装的现有模块：
- ToolGuardMixin._check_safety
- rule_engine.py
- safety_guard.py
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .core import Bidder, BidderType, Bid, AuctionOutcome

logger = logging.getLogger(__name__)


@dataclass
class VetoResult:
    """Veto检查结果."""
    bidder_id: str
    reason: str
    risk_score: float = 1.0  # 0-1, 1=最高风险
    category: str = ""       # safety/permission/cost/compliance
    metadata: dict = field(default_factory=dict)


class VetoBidder(Bidder):
    """VetoBidder基类 — RuleLayer的参与者.

    子类只需实现:
    - check_veto(context) -> Optional[VetoResult]
    """

    @property
    def bidder_type(self) -> BidderType:
        return BidderType.VETO

    async def bid(self, context: dict) -> Bid:
        """VetoBidder的bid返回风险分."""
        result = await self.check_veto(context)
        risk = result.risk_score if result else 0.0
        return Bid(
            bidder_id=self.bidder_id,
            bidder_type=BidderType.VETO,
            amount=risk,
            confidence=1.0 if result else 0.0,
            estimated_quality=1.0 - risk,
            reason=result.reason if result else "passed",
        )

    async def execute(self, context: dict) -> Any:
        """VetoBidder不执行任务，只做检查."""
        return None

    async def feedback(self, outcome: AuctionOutcome) -> None:
        """VetoBidder不需要反馈学习."""
        pass

    @property
    def category(self) -> str:
        """Veto类别: safety/permission/cost/compliance."""
        return "general"

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查是否应该veto — 子类必须实现."""
        raise NotImplementedError


class RuleLayer:
    """规则层 — 确定性决策.

    执行逻辑：
    1. 遍历所有注册的VetoBidder
    2. 任一返回VetoResult = 拒绝
    3. 全部通过 = 放行
    """

    def __init__(self):
        self._bidders: list[VetoBidder] = []

    def register(self, bidder: VetoBidder) -> None:
        """注册VetoBidder."""
        if not isinstance(bidder, VetoBidder):
            raise TypeError(f"RuleLayer only accepts VetoBidder, got {type(bidder)}")
        self._bidders.append(bidder)

    async def evaluate(self, context: dict) -> Optional[VetoResult]:
        """评估所有VetoBidder — 任一拒绝=整体拒绝."""
        for bidder in self._bidders:
            try:
                result = await bidder.check_veto(context)
                if result:
                    logger.info(
                        "RuleLayer: VETO by [%s] category=%s reason=%s",
                        result.bidder_id, result.category, result.reason,
                    )
                    return result
            except Exception as e:
                logger.error("RuleLayer: bidder [%s] check failed: %s", bidder.bidder_id, e)
                # Veto检查失败时保守拒绝
                return VetoResult(
                    bidder_id=bidder.bidder_id,
                    reason=f"Veto check error: {e}",
                    risk_score=1.0,
                    category="error",
                )
        return None

    @property
    def bidders(self) -> list[VetoBidder]:
        return list(self._bidders)
