# -*- coding: utf-8 -*-
"""SafetyVetoBidder - 安全检查Veto.

包装现有模块：
- ToolGuardMixin._check_safety
- safety_guard.py

Veto条件：
- 危险路径检测（rm -rf, /etc/passwd等）
- 敏感信息泄露（API Key, PII）
- 危险命令注入
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from ..rule_layer import VetoBidder, VetoResult

logger = logging.getLogger(__name__)

# 危险路径模式
_DANGEROUS_PATH_PATTERNS = [
    re.compile(r"rm\s+-rf\s+/", re.IGNORECASE),
    re.compile(r"/etc/passwd", re.IGNORECASE),
    re.compile(r"/etc/shadow", re.IGNORECASE),
    re.compile(r"dd\s+if=.*of=/dev/", re.IGNORECASE),
    re.compile(r"mkfs\.", re.IGNORECASE),
    re.compile(r":\(\)\{.*;\}\s*;", re.IGNORECASE),  # fork bomb
]

# 敏感信息模式
_SENSITIVE_PATTERNS = [
    re.compile(r"(?:sk-|api_key|apikey|secret|token|password)\s*[=:]\s*['\"]?[a-zA-Z0-9_-]{20,}", re.IGNORECASE),
    re.compile(r"(?:AKIA|ABIA|ACCA|ASIA)[0-9A-Z]{16}"),  # AWS key patterns
]

# 危险命令模式
_DANGEROUS_COMMAND_PATTERNS = [
    re.compile(r"curl\s+.*\|\s*sh", re.IGNORECASE),
    re.compile(r"wget\s+.*\|\s*bash", re.IGNORECASE),
    re.compile(r"chmod\s+777", re.IGNORECASE),
    re.compile(r"eval\s+\(", re.IGNORECASE),
]


class SafetyVetoBidder(VetoBidder):
    """安全检查VetoBidder — 安全是不可妥协的底线.

    检查维度：
    1. 危险路径 — rm -rf /, /etc/passwd等
    2. 敏感信息 — API Key, PII泄露
    3. 危险命令 — curl|sh, eval等
    """

    def __init__(self, extra_dangerous_patterns: Optional[list[str]] = None):
        self._extra_patterns = []
        if extra_dangerous_patterns:
            self._extra_patterns = [re.compile(p, re.IGNORECASE) for p in extra_dangerous_patterns]

    @property
    def bidder_id(self) -> str:
        return "safety_veto"

    @property
    def category(self) -> str:
        return "safety"

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查安全风险."""
        # 检查工具参数中的危险内容
        args = context.get("args", {})
        tool_name = context.get("tool_name", "")

        # 合并所有需要检查的文本
        text_to_check = " ".join(str(v) for v in args.values())
        text_to_check += " " + tool_name

        # 1. 危险路径检查
        for pattern in _DANGEROUS_PATH_PATTERNS:
            if pattern.search(text_to_check):
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Dangerous path/command detected: {pattern.pattern}",
                    risk_score=1.0,
                    category="safety",
                )

        # 2. 敏感信息检查
        for pattern in _SENSITIVE_PATTERNS:
            if pattern.search(text_to_check):
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Sensitive information detected: {pattern.pattern}",
                    risk_score=0.9,
                    category="safety",
                )

        # 3. 危险命令检查
        for pattern in _DANGEROUS_COMMAND_PATTERNS:
            if pattern.search(text_to_check):
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Dangerous command detected: {pattern.pattern}",
                    risk_score=0.8,
                    category="safety",
                )

        # 4. 自定义模式检查
        for pattern in self._extra_patterns:
            if pattern.search(text_to_check):
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Custom dangerous pattern detected: {pattern.pattern}",
                    risk_score=0.7,
                    category="safety",
                )

        return None
