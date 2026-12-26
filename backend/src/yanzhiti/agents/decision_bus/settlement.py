# -*- coding: utf-8 -*-
"""x402结算接口 — HTTP层微支付.

驱动来源：R1 Google/Coinbase x402协议
核心价值：Agent消费单次$0.001-0.01，需要微支付结算
当前实现：接口定义 + 内存模拟，未来可对接真实x402

x402协议核心：
1. HTTP 402 Payment Required
2. 支付头中嵌入金额+收款方
3. 服务端验证后返回内容
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class SettlementRecord:
    """结算记录."""
    payer_id: str
    payee_id: str
    amount: float
    currency: str = "USD"
    timestamp: float = field(default_factory=time.time)
    transaction_id: str = ""
    status: str = "pending"  # pending/settled/failed
    metadata: dict = field(default_factory=dict)


class SettlementProvider(ABC):
    """结算提供者接口 — 可插拔.

    实现可以是：
    1. InMemorySettlement — 内存模拟（开发/测试）
    2. X402Settlement — 对接x402协议（生产）
    3. BlockchainSettlement — 链上结算（未来）
    """

    @abstractmethod
    async def settle(self, record: SettlementRecord) -> SettlementRecord:
        """执行结算."""
        ...

    @abstractmethod
    async def verify(self, transaction_id: str) -> Optional[SettlementRecord]:
        """验证结算."""
        ...

    @abstractmethod
    def get_balance(self, agent_id: str) -> float:
        """获取余额."""
        ...


class InMemorySettlement(SettlementProvider):
    """内存模拟结算 — 开发/测试用.

    不涉及真实货币，仅模拟结算流程.
    """

    def __init__(self, initial_balance: float = 100.0):
        self._balances: dict[str, float] = {}
        self._transactions: list[SettlementRecord] = []
        self._initial_balance = initial_balance
        self._tx_counter = 0

    def _ensure_balance(self, agent_id: str) -> None:
        if agent_id not in self._balances:
            self._balances[agent_id] = self._initial_balance

    async def settle(self, record: SettlementRecord) -> SettlementRecord:
        """模拟结算 — 从payer扣款，给payee加款."""
        self._ensure_balance(record.payer_id)
        self._ensure_balance(record.payee_id)

        if self._balances[record.payer_id] < record.amount:
            record.status = "failed"
            record.metadata["failure_reason"] = "insufficient_balance"
            self._transactions.append(record)
            return record

        self._balances[record.payer_id] -= record.amount
        self._balances[record.payee_id] += record.amount

        self._tx_counter += 1
        record.transaction_id = f"tx_{self._tx_counter:06d}"
        record.status = "settled"
        self._transactions.append(record)

        logger.debug(
            "InMemorySettlement: %s → %s $%.4f [%s]",
            record.payer_id, record.payee_id, record.amount, record.transaction_id,
        )
        return record

    async def verify(self, transaction_id: str) -> Optional[SettlementRecord]:
        """验证结算."""
        for tx in self._transactions:
            if tx.transaction_id == transaction_id:
                return tx
        return None

    def get_balance(self, agent_id: str) -> float:
        """获取余额."""
        self._ensure_balance(agent_id)
        return self._balances[agent_id]

    def get_stats(self) -> dict:
        """获取结算统计."""
        settled = [t for t in self._transactions if t.status == "settled"]
        failed = [t for t in self._transactions if t.status == "failed"]
        return {
            "total_transactions": len(self._transactions),
            "settled": len(settled),
            "failed": len(failed),
            "total_volume": sum(t.amount for t in settled),
        }
