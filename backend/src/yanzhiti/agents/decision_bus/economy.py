# -*- coding: utf-8 -*-
"""EconomyState - 全局经济状态，三层共享.

核心机制：
1. Vickrey结算 — winner从treasury获得第二价（资金循环）
2. 渐进式收租 — sigmoid曲线，高余额高税率，租金入treasury
3. 破产回收 — 破产bidder由treasury注资重置为initial_balance
4. 复制繁殖 — 高余额+高成功率的bidder可被复制
5. 大重置兜底 — 通胀超阈值时自动触发
6. 10K轮稳定性 — 资金循环而非凭空创造
"""

from __future__ import annotations

import logging
import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class AgentBalance:
    """单个Bidder的经济状态."""
    bidder_id: str
    balance: float = 100.0
    total_earned: float = 0.0
    total_spent: float = 0.0
    success_count: int = 0
    failure_count: int = 0
    price_history: deque = field(default_factory=lambda: deque(maxlen=100))

    @property
    def success_rate(self) -> float:
        total = self.success_count + self.failure_count
        if total == 0:
            return 0.0
        return self.success_count / total

    def to_dict(self) -> dict:
        return {
            "bidder_id": self.bidder_id,
            "balance": self.balance,
            "total_earned": self.total_earned,
            "total_spent": self.total_spent,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "success_rate": self.success_rate,
        }


class EconomyState:
    """全局经济状态 — 三层共享.

    设计原则：
    - Vickrey第二价结算 — 低价不会赢，出价真实
    - 资金循环 — treasury收租、支付结算，资金不凭空创造
    - 渐进式收租 — sigmoid曲线，高余额高税率
    - 破产回收 — treasury注资重置
    - 大重置兜底 — 通胀超阈值时自动触发
    """

    MAX_PRICE_HISTORY = 100  # 每个bidder最多保留100条价格记录
    INFLATION_GUARD_MULTIPLIER = 10  # 总余额超过 initial_balance * N * 此值时触发大重置

    def __init__(
        self,
        rent_rate: float = 0.01,
        bankruptcy_threshold: float = 0.0,
        replication_threshold_balance: float = 200.0,
        replication_threshold_success_rate: float = 0.8,
        initial_balance: float = 100.0,
    ):
        self._balances: dict[str, AgentBalance] = {}
        self._rent_rate = rent_rate
        self._bankruptcy_threshold = bankruptcy_threshold
        self._replication_threshold_balance = replication_threshold_balance
        self._replication_threshold_success_rate = replication_threshold_success_rate
        self._initial_balance = initial_balance
        # Treasury: 收租入账，结算出账，资金循环
        self._treasury: float = 0.0
        # 操作计数
        self._settle_count: int = 0
        self._rent_count: int = 0
        # Stats cache
        self._stats_cache: Optional[dict] = None
        self._stats_dirty: bool = True

    def _invalidate_stats_cache(self) -> None:
        """标记统计缓存为脏."""
        self._stats_dirty = True
        self._stats_cache = None

    def _progressive_rent_rate(self, balance: float) -> float:
        """渐进式租金率 — sigmoid曲线，高余额高税率.

        effective_rate = rent_rate * 2 * sigmoid((balance - initial_balance) / initial_balance)
        balance = initial_balance → sigmoid(0) = 0.5 → rate = rent_rate (兼容旧行为)
        balance = 2 * initial_balance → sigmoid(1) ≈ 0.73 → rate ≈ rent_rate * 1.46
        balance = 0 → sigmoid(-1) ≈ 0.27 → rate ≈ rent_rate * 0.54
        """
        normalized = (balance - self._initial_balance) / self._initial_balance
        sigmoid_val = 1.0 / (1.0 + math.exp(-normalized))
        return self._rent_rate * 2.0 * sigmoid_val

    def ensure_balance(self, bidder_id: str) -> None:
        """确保bidder有余额记录."""
        if bidder_id not in self._balances:
            self._balances[bidder_id] = AgentBalance(bidder_id=bidder_id, balance=self._initial_balance)
            self._invalidate_stats_cache()

    def settle(self, outcome: Any) -> None:
        """结算一次拍卖 — Vickrey: winner从treasury获得第二价.

        资金流向：treasury → winner
        允许treasury为负（债务模式），后续租金补充.
        """
        winner_id = outcome.winner_id
        self.ensure_balance(winner_id)

        winner = self._balances[winner_id]

        # 从treasury支付winner（资金循环，不凭空创造）
        payment = outcome.second_price
        self._treasury -= payment

        winner.balance += payment
        winner.total_earned += payment
        winner.success_count += 1

        # 记录价格历史（deque自动截断）
        winner.price_history.append(outcome.second_price)

        for bid in outcome.all_bids:
            if bid.bidder_id != winner_id:
                self.ensure_balance(bid.bidder_id)
                loser = self._balances[bid.bidder_id]
                loser.failure_count += 1

        self._settle_count += 1
        self._invalidate_stats_cache()

        # 通胀守卫
        self._check_inflation_guard()

    def charge_rent(self) -> list[str]:
        """渐进式收租 — sigmoid曲线，高余额高税率.

        资金流向：bidder → treasury
        破产bidder由treasury注资重置为initial_balance.
        """
        bankrupt = []
        for b in self._balances.values():
            effective_rate = self._progressive_rent_rate(b.balance)
            rent = b.balance * effective_rate
            b.balance -= rent
            b.total_spent += rent
            self._treasury += rent  # 租金进入treasury
            if b.balance <= self._bankruptcy_threshold:
                bankrupt.append(b.bidder_id)
                logger.warning("EconomyState: bidder [%s] bankrupt (balance=%.2f)", b.bidder_id, b.balance)
                # 破产回收：treasury注资重置
                bailout = self._initial_balance - b.balance
                self._treasury -= bailout
                b.balance = self._initial_balance
                logger.info(
                    "EconomyState: bidder [%s] bailed out to %.2f (treasury=%.2f)",
                    b.bidder_id, b.balance, self._treasury,
                )

        self._rent_count += 1
        self._invalidate_stats_cache()

        # 通胀守卫
        self._check_inflation_guard()

        return bankrupt

    def _check_inflation_guard(self) -> None:
        """通胀守卫 — 总余额超过阈值时自动触发大重置."""
        if not self._balances:
            return
        total_balance = sum(b.balance for b in self._balances.values())
        threshold = self._initial_balance * len(self._balances) * self.INFLATION_GUARD_MULTIPLIER
        if total_balance > threshold:
            logger.warning(
                "EconomyState: INFLATION GUARD triggered (total=%.2f > threshold=%.2f)",
                total_balance, threshold,
            )
            self.great_reset()

    def check_replication(self) -> list[str]:
        """检查谁可以被复制 — 高余额+高成功率."""
        replicable = []
        for b in self._balances.values():
            if (
                b.balance > self._replication_threshold_balance
                and b.success_rate > self._replication_threshold_success_rate
                and b.success_count > 5
            ):
                replicable.append(b.bidder_id)
        return replicable

    def great_reset(self) -> None:
        """大重置 — 所有bidder恢复初始值，treasury清零."""
        logger.warning("EconomyState: GREAT RESET — all balances restored to initial value")
        for b in self._balances.values():
            b.balance = self._initial_balance
        self._treasury = 0.0
        self._invalidate_stats_cache()

    def get_balance(self, bidder_id: str) -> Optional[AgentBalance]:
        """获取bidder余额."""
        return self._balances.get(bidder_id)

    def get_all_balances(self) -> dict[str, AgentBalance]:
        """获取所有bidder余额."""
        return dict(self._balances)

    def get_stats(self) -> dict:
        """获取经济统计（带缓存）."""
        if not self._stats_dirty and self._stats_cache is not None:
            return self._stats_cache

        total_balance = sum(b.balance for b in self._balances.values())
        total_success = sum(b.success_count for b in self._balances.values())
        total_failure = sum(b.failure_count for b in self._balances.values())

        self._stats_cache = {
            "active_bidders": len(self._balances),
            "total_balance": total_balance,
            "total_success": total_success,
            "total_failure": total_failure,
            "overall_success_rate": total_success / (total_success + total_failure) if (total_success + total_failure) > 0 else 0.0,
            "treasury": self._treasury,
            "settle_count": self._settle_count,
            "rent_count": self._rent_count,
        }
        self._stats_dirty = False
        return self._stats_cache
