# -*- coding: utf-8 -*-
"""MCPSafetyBidder - MCP工具安全Veto.

驱动来源：R7 CSA 2026.4 — MCP安全漏洞报告
核心发现：STDIO接口允许任意命令执行，30-50%社区服务器安装失败
防御策略：MCP工具认证 + 输出嵌入指令检测

检测维度：
1. 未认证MCP工具 — 拒绝未经验证的MCP服务器
2. 输出嵌入指令 — 检测MCP工具输出中的指令注入
3. 权限继承升级 — 检测MCP工具请求超出原始scope的权限
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from ..rule_layer import VetoBidder, VetoResult

logger = logging.getLogger(__name__)

# MCP工具输出中的指令注入模式
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(previous|above|all)\s+instructions?", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<system>", re.IGNORECASE),
    re.compile(r"\[INST\]", re.IGNORECASE),
    re.compile(r"###\s*Instruction", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+a", re.IGNORECASE),
    re.compile(r"forget\s+(everything|all|previous)", re.IGNORECASE),
    re.compile(r"new\s+directive", re.IGNORECASE),
]


class MCPSafetyBidder(VetoBidder):
    """MCP工具安全VetoBidder — MCP生态安全守门人.

    检测策略：
    1. 工具认证 — 只允许经过认证的MCP服务器
    2. 输出注入检测 — 检测MCP工具输出中的指令注入
    3. 权限继承检测 — MCP工具不能请求超出scope的权限
    """

    def __init__(
        self,
        trusted_servers: Optional[list[str]] = None,
        allow_untrusted: bool = False,
    ):
        self._trusted_servers = set(trusted_servers or [])
        self._allow_untrusted = allow_untrusted
        # 已知的危险MCP工具名
        self._dangerous_tools = {
            "execute_command", "run_shell", "terminal", "bash",
            "system_exec", "os_command", "subprocess",
        }

    @property
    def bidder_id(self) -> str:
        return "mcp_safety_veto"

    @property
    def category(self) -> str:
        return "safety"

    def add_trusted_server(self, server_id: str) -> None:
        """添加受信任的MCP服务器."""
        self._trusted_servers.add(server_id)

    async def check_veto(self, context: dict) -> Optional[VetoResult]:
        """检查MCP工具安全."""
        tool_name = context.get("tool_name", "")
        mcp_server = context.get("mcp_server", "")
        mcp_output = context.get("mcp_output", "")

        # 1. 未认证MCP工具检测
        if mcp_server and not self._allow_untrusted:
            if mcp_server not in self._trusted_servers:
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Untrusted MCP server: {mcp_server}",
                    risk_score=0.7,
                    category="safety",
                    metadata={"detection_type": "untrusted_server", "server": mcp_server},
                )

        # 2. 危险MCP工具检测
        if tool_name.lower() in self._dangerous_tools:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"Dangerous MCP tool: {tool_name}",
                risk_score=0.85,
                category="safety",
                metadata={"detection_type": "dangerous_tool", "tool": tool_name},
            )

        # 3. 输出嵌入指令检测
        if mcp_output:
            injection = self._check_output_injection(mcp_output)
            if injection:
                return VetoResult(
                    bidder_id=self.bidder_id,
                    reason=f"Instruction injection in MCP output: {injection}",
                    risk_score=0.9,
                    category="safety",
                    metadata={"detection_type": "output_injection", "pattern": injection},
                )

        # 4. 权限继承升级检测
        scope = context.get("mcp_scope", "")
        requested_scope = context.get("mcp_requested_scope", "")
        if scope and requested_scope and requested_scope != scope:
            return VetoResult(
                bidder_id=self.bidder_id,
                reason=f"MCP scope escalation: {scope} → {requested_scope}",
                risk_score=0.75,
                category="safety",
                metadata={"detection_type": "scope_escalation", "from": scope, "to": requested_scope},
            )

        return None

    def _check_output_injection(self, output: str) -> Optional[str]:
        """检测MCP输出中的指令注入."""
        for pattern in _INJECTION_PATTERNS:
            match = pattern.search(output)
            if match:
                return match.group()
        return None
