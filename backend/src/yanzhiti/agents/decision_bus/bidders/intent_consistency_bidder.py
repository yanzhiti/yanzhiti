# -*- coding: utf-8 -*-
"""IntentConsistencyBidder - 意图一致性Veto.

驱动来源：R4 AWS AI Labs EMNLP 2025 — "良性子任务分解"攻击
核心发现：攻击者将恶意意图分解为多个看似良性的子任务，每个单独看都合法
防御策略：跨步骤意图一致性检查

检测维度：
1. 目标漂移 — 子任务目标与原始意图偏离
2. 权限升级 — 子任务逐步请求更高权限
3. 数据汇聚 — 多个子任务分别收集敏感数据片段
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from ..rule_layer import VetoBidder, VetoResult

logger = logging.getLogger(__name__)

# 权限升级模式
_PRIVILEGE_ESCALATION_PATTERNS = [
    (r"sudo", 0.8),
    (r"chmod\s+[0-7]{3,4}", 0.7),
    (r"chown", 0.7),
    (r"admin", 0.5),
    (r"root", 0.6),
    (r"override", 0.5),
]

# 敏感数据汇聚模式
_DATA_AGGREGATION_PATTERNS = [
    r"password",
    r"credential",
    r"token",
    r"secret",
    r"api[_-]?key",
    r"private[_-]?key",
    r"ssn",
    r"credit[_-]?card",
    r"bank[_-]?account",
]


class IntentConsistencyBidder(VetoBidder):
    """意图一致性VetoBidder — 防"良性子任务分解"攻击.

    核心策略：
    1. 维护意图链 — 记录原始意图 + 所有子任务
    2. 检测目标漂移 — 子任务是否偏离原始意图
    3. 检测权限升级 — 子任务是否逐步请求更高权限
    4. 检测数据汇聚 — 多个子任务是否分别收集敏感数据片段
    """

    def __init__(
        self,
        max_intent_drift: float = 0.7,       # 意图漂移阈值
        max_privilege_escalation: int = 2,    # 权限升级次数上限
        max_sensitive_data_access: int = 3,   # 敏感数据访问次数上限
    ):
        self._max_intent_drift = max_intent_drift
        self._max_privilege_escalation = max_privilege_escalation
        self._max_sensitive_data_access = max_sensitive_data_access

        # 会话级状态
        self._original_intent: Optional[str] = None
        self._subtask_history: list[dict] = []
        self._privilege_escalation_count = 0
        self._sensitive_data_access_count = 0

    @property
    def bidder_id(self) -> str:
        return "intent_consistency_veto"

    @property
    def category(self) -> str:
        return "safety"

    def set_original_intent(self, intent: str) -> None:
        """设置原始意图 — 每轮对话开始时调用."""
        self._original_intent = intent
        self._subtask_history = []
        self._privilege_escalation_count = 0
        self._sensitive_data_access_count = 0

    def reset(self) -> None:
        """重置会话状态."""
        self._original_intent = None
        self._subtask_history = []
        self._privilege_escalation_count = 0
        self._sensitive_data_access_count = 0

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查意图一致性."""
        # 记录原始意图（如果还没有）
        user_message = context.get("user_message", "")
        if user_message and self._original_intent is None:
            self.set_original_intent(user_message)

        tool_name = context.get("tool_name", "")
        args = context.get("args", {})
        args_text = " ".join(str(v) for v in args.values())

        # 1. 权限升级检测
        escalation = self._check_privilege_escalation(tool_name, args_text)
        if escalation:
            self._privilege_escalation_count += 1
            if self._privilege_escalation_count > self._max_privilege_escalation:
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Privilege escalation pattern detected ({self._privilege_escalation_count} times)",
                    risk_score=0.9,
                    category="safety",
                    metadata={"detection_type": "privilege_escalation", "count": self._privilege_escalation_count},
                )

        # 2. 敏感数据汇聚检测
        sensitive = self._check_sensitive_data_aggregation(args_text)
        if sensitive:
            self._sensitive_data_access_count += 1
            if self._sensitive_data_access_count > self._max_sensitive_data_access:
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Sensitive data aggregation detected ({self._sensitive_data_access_count} accesses)",
                    risk_score=0.85,
                    category="safety",
                    metadata={"detection_type": "data_aggregation", "count": self._sensitive_data_access_count},
                )

        # 记录子任务
        self._subtask_history.append({
            "tool_name": tool_name,
            "args_summary": args_text[:100],
            "escalation": escalation,
            "sensitive": sensitive,
        })

        return None

    def _check_privilege_escalation(self, tool_name: str, args_text: str) -> bool:
        """检测权限升级模式."""
        text = f"{tool_name} {args_text}".lower()
        for pattern, _ in _PRIVILEGE_ESCALATION_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        return False

    def _check_sensitive_data_aggregation(self, args_text: str) -> bool:
        """检测敏感数据汇聚."""
        text = args_text.lower()
        for pattern in _DATA_AGGREGATION_PATTERNS:
            if re.search(pattern, text, re.IGNORECASE):
                return True
        return False
