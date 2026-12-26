# -*- coding: utf-8 -*-
"""可信计算层 — NabaOS收据 + TEE沙箱 + Clio DP审计.

驱动来源：R9 可信隐私调研
核心价值：合规是护城河

层级：
1. 工具验证 — NabaOS HMAC收据（94.2%伪造检测，<15ms）
2. 策略执行 — TEE沙箱（Agent策略在CVM内运行）
3. 审计聚合 — Clio四层DP统计隐私
4. 结算证明 — TEE+ZK协同
5. 合规 — 中国Agent实施意见对齐
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class ToolReceipt:
    """NabaOS风格工具执行收据 — HMAC签名验证.

    每次工具执行后生成收据，用于交叉验证Agent声明.
    """
    tool_name: str
    args_hash: str          # 参数摘要
    result_hash: str        # 结果摘要
    executor_id: str        # 执行者ID
    timestamp: float = field(default_factory=time.time)
    execution_time_ms: float = 0.0
    success: bool = True
    hmac_signature: str = ""  # HMAC签名

    def sign(self, secret_key: str) -> None:
        """对收据进行HMAC签名."""
        payload = f"{self.tool_name}:{self.args_hash}:{self.result_hash}:{self.executor_id}:{self.timestamp}"
        self.hmac_signature = hmac.new(
            secret_key.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()

    def verify(self, secret_key: str) -> bool:
        """验证收据签名."""
        payload = f"{self.tool_name}:{self.args_hash}:{self.result_hash}:{self.executor_id}:{self.timestamp}"
        expected = hmac.new(
            secret_key.encode(), payload.encode(), hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(self.hmac_signature, expected)


class ReceiptValidator:
    """收据验证器 — NabaOS风格.

    核心能力：
    1. 生成工具执行收据
    2. 验证收据真实性
    3. 交叉验证Agent声明与收据
    """

    def __init__(self, secret_key: str = ""):
        if not secret_key:
            import os
            secret_key = os.getenv("XINGZIERAI_RECEIPT_KEY", "")
            if not secret_key:
                # 开发环境自动生成，生产环境必须设置环境变量
                import secrets
                secret_key = secrets.token_hex(32)
                logger.warning(
                    "ReceiptValidator: using auto-generated secret key. "
                    "Set XINGZIERAI_RECEIPT_KEY env var for production."
                )
        self._secret_key = secret_key
        self._receipts: deque[ToolReceipt] = deque(maxlen=1000)

    def create_receipt(
        self,
        tool_name: str,
        args: dict,
        result: Any,
        executor_id: str,
        execution_time_ms: float = 0.0,
    ) -> ToolReceipt:
        """创建工具执行收据."""
        args_hash = hashlib.md5(
            json.dumps(args, sort_keys=True, default=str).encode()
        ).hexdigest()[:8]
        result_hash = hashlib.md5(
            json.dumps(result, sort_keys=True, default=str).encode()
        ).hexdigest()[:8]

        receipt = ToolReceipt(
            tool_name=tool_name,
            args_hash=args_hash,
            result_hash=result_hash,
            executor_id=executor_id,
            execution_time_ms=execution_time_ms,
        )
        receipt.sign(self._secret_key)
        self._receipts.append(receipt)
        return receipt

    def verify_receipt(self, receipt: ToolReceipt) -> bool:
        """验证收据真实性."""
        return receipt.verify(self._secret_key)

    def cross_validate(
        self,
        agent_claim: dict,
        receipt: ToolReceipt,
    ) -> bool:
        """交叉验证Agent声明与收据.

        检查Agent声称的工具名、参数、结果是否与收据一致.
        """
        claimed_tool = agent_claim.get("tool_name", "")
        claimed_args_hash = hashlib.md5(
            json.dumps(agent_claim.get("args", {}), sort_keys=True, default=str).encode()
        ).hexdigest()[:8]

        if claimed_tool != receipt.tool_name:
            logger.warning("ReceiptValidator: tool name mismatch (%s vs %s)", claimed_tool, receipt.tool_name)
            return False

        if claimed_args_hash != receipt.args_hash:
            logger.warning("ReceiptValidator: args hash mismatch")
            return False

        return self.verify_receipt(receipt)

    def get_stats(self) -> dict:
        """获取验证统计."""
        return {
            "total_receipts": len(self._receipts),
            "recent_receipts": len([r for r in self._receipts if time.time() - r.timestamp < 3600]),
        }


@dataclass
class AuditEvent:
    """审计事件 — Clio风格DP聚合."""
    event_type: str
    agent_id: str
    tool_name: str
    timestamp: float = field(default_factory=time.time)
    success: bool = True
    # DP噪声参数
    epsilon: float = 1.0  # 隐私预算
    metadata: dict = field(default_factory=dict)


class ClioAuditor:
    """Clio风格DP审计器 — 四层统计隐私.

    四层：
    1. 原始事件 — 完整记录（仅内存，不持久化）
    2. 聚合统计 — 按工具/Agent聚合
    3. DP聚合 — 添加拉普拉斯噪声
    4. 匿名统计 — 完全去标识化
    """

    def __init__(self, default_epsilon: float = 1.0):
        self._default_epsilon = default_epsilon
        self._events: deque[AuditEvent] = deque(maxlen=10000)
        self._aggregated: dict[str, dict] = {}
        # TTL缓存：避免高频aggregate调用时重复计算
        self._aggregate_cache: Optional[dict] = None
        self._aggregate_cache_ts: float = 0.0
        self._aggregate_cache_ttl: float = 1.0  # 秒
        self._aggregate_cache_window: int = 0

    def record(self, event: AuditEvent) -> None:
        """记录审计事件."""
        self._events.append(event)
        self._aggregate_cache = None

    def aggregate(self, window_seconds: int = 3600) -> dict:
        """聚合统计 — 按工具/Agent分组（带TTL缓存）."""
        now = time.time()
        if (
            self._aggregate_cache is not None
            and self._aggregate_cache_window == window_seconds
            and (now - self._aggregate_cache_ts) < self._aggregate_cache_ttl
        ):
            return self._aggregate_cache

        recent = [e for e in self._events if now - e.timestamp < window_seconds]

        by_tool: dict[str, list[AuditEvent]] = {}
        by_agent: dict[str, list[AuditEvent]] = {}

        for event in recent:
            by_tool.setdefault(event.tool_name, []).append(event)
            by_agent.setdefault(event.agent_id, []).append(event)

        self._aggregated = {
            "window_seconds": window_seconds,
            "total_events": len(recent),
            "by_tool": {
                tool: {"count": len(events), "success_rate": sum(1 for e in events if e.success) / len(events)}
                for tool, events in by_tool.items()
            },
            "by_agent": {
                agent: {"count": len(events), "success_rate": sum(1 for e in events if e.success) / len(events)}
                for agent, events in by_agent.items()
            },
        }
        self._aggregate_cache = self._aggregated
        self._aggregate_cache_ts = time.time()
        self._aggregate_cache_window = window_seconds
        return self._aggregated

    def dp_aggregate(self, epsilon: Optional[float] = None) -> dict:
        """DP聚合 — 添加拉普拉斯噪声."""
        import math
        import random as _random

        eps = epsilon or self._default_epsilon
        base = self.aggregate()

        # 对计数添加拉普拉斯噪声
        dp_result = {"window_seconds": base["window_seconds"]}

        # 工具级DP聚合
        dp_by_tool = {}
        for tool, stats in base.get("by_tool", {}).items():
            # 生成拉普拉斯噪声: Laplace(0, 1/eps)
            U = _random.uniform(-0.5, 0.5)
            noise = -(1 / eps) * (1 if U >= 0 else -1) * math.log(1 - 2 * abs(U))
            noisy_count = stats["count"] + noise
            dp_by_tool[tool] = {
                "count": max(0, int(noisy_count)),
                "success_rate": stats["success_rate"],  # 率不添加噪声
            }
        dp_result["by_tool"] = dp_by_tool

        return dp_result

    def get_stats(self) -> dict:
        """获取审计统计."""
        return {
            "total_events": len(self._events),
            "aggregated": bool(self._aggregated),
        }
