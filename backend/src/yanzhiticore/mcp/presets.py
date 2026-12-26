# -*- coding: utf-8 -*-
"""MCP 工具预置库（借鉴 Ruflow 的 259 个 MCP 工具广度，补齐"云端执行"短板）.

目标（来自调研对比报告"来自 Ruflow —— 工程化编排范式"第 5 条）：
  YanZhiTi 的 ``MCPClient`` 已支持 stdio/http/sse，但缺 *开箱即用* 的
  工具预置。本模块补齐三类高频"云端执行"工具，使 agent 具备：
    - browser   : 浏览器自动化（对标 Grok 云端电脑 / Ruflow browser MCP）
    - terminal  : 远程/本地终端执行（执行脚本、运维）
    - deploy    : 部署/发布（推送、流水线触发）

用法：
    from yanzhiticore.mcp.presets import BrowserMCP, TerminalMCP, DeployMCP
    client = BrowserMCP(headless=True).to_client()   # 返回 MCPClient 实例
    # 再 list_tools() / get_tool("navigate") 接入 toolkit

注意：本模块只产出 *配置/构造*，不自动拉起第三方进程；具体 server 二进制
需由部署方提供（符合 YanZhiTi 私有化、厂商无关原则）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ._config import HttpMCPConfig, StdioMCPConfig
from ._mcp_client import MCPClient


# ---------------------------------------------------------------------------
# 基础预置
# ---------------------------------------------------------------------------
@dataclass
class MCPPreset:
    """MCP 预置基类：封装 server 命令/URL 与默认启用工具。"""

    name: str
    enabled_tools: Optional[List[str]] = None
    timeout: Optional[float] = 60.0

    def build_config(self) -> Any:  # pragma: no cover - 子类实现
        raise NotImplementedError

    def to_client(self, stateful: bool = True) -> MCPClient:
        """生成 MCPClient 实例。"""
        return MCPClient(
            name=self.name,
            is_stateful=stateful,
            mcp_config=self.build_config(),
            enable_tools=self.enabled_tools,
            execution_timeout=self.timeout,
        )


@dataclass
class StdioPreset(MCPPreset):
    """STDIO 型预置（本地进程）。"""

    command: str = ""
    args: List[str] = field(default_factory=list)
    env: Optional[Dict[str, str]] = None
    cwd: Optional[str] = None

    def build_config(self) -> StdioMCPConfig:
        return StdioMCPConfig(
            type="stdio_mcp",
            command=self.command,
            args=self.args,
            env=self.env,
            cwd=self.cwd,
        )


@dataclass
class HttpPreset(MCPPreset):
    """HTTP/SSE 型预置（远程 server，可对标"云端电脑"）。"""

    url: str = ""
    headers: Optional[Dict[str, str]] = None
    http_timeout: float = 30.0

    def build_config(self) -> HttpMCPConfig:
        return HttpMCPConfig(
            type="http_mcp",
            url=self.url,
            headers=self.headers,
            timeout=self.http_timeout,
        )


# ---------------------------------------------------------------------------
# 1. 浏览器自动化（云端执行核心能力）
# ---------------------------------------------------------------------------
class BrowserMCP(StdioPreset):
    """浏览器自动化 MCP（对标 Playwright/puppeteer server）。

    提供 navigate / click / fill / screenshot / extract 等工具，补齐
    Grok 式"云端电脑"的网页操作短板。
    """

    def __init__(
        self,
        headless: bool = True,
        executable: str = "mcp-server-playwright",
        enabled_tools: Optional[List[str]] = None,
        timeout: float = 120.0,
    ):
        super().__init__(
            name="browser",
            enabled_tools=enabled_tools,
            timeout=timeout,
            command=executable,
            args=["--headless"] if headless else [],
        )

    # 语义化快捷方法（让上层以"业务意图"而非裸工具名调用）
    def available_capabilities(self) -> List[str]:
        return ["navigate", "click", "fill", "screenshot", "extract", "back", "forward"]


# ---------------------------------------------------------------------------
# 2. 终端执行
# ---------------------------------------------------------------------------
class TerminalMCP(StdioPreset):
    """终端执行 MCP（执行脚本、运维命令）。

    注意：属高危工具，默认只在受控环境启用；生产须配合 YanZhiTi 的
    安全护栏与人工复核（aidefence 思路）。
    """

    def __init__(
        self,
        shell: str = "bash",
        workdir: Optional[str] = None,
        enabled_tools: Optional[List[str]] = None,
        timeout: float = 60.0,
    ):
        super().__init__(
            name="terminal",
            enabled_tools=enabled_tools or ["execute", "read_file", "write_file"],
            timeout=timeout,
            command="mcp-server-terminal",
            args=[f"--shell={shell}"],
            cwd=workdir,
        )

    def available_capabilities(self) -> List[str]:
        return ["execute", "read_file", "write_file", "list_dir"]


# ---------------------------------------------------------------------------
# 3. 部署 / 发布
# ---------------------------------------------------------------------------
class DeployMCP(HttpPreset):
    """部署/发布 MCP（推送制品、触发流水线、查询发布状态）。

    连接到组织内 CI/CD 网关（HTTP），实现"部署类工具"广度。
    """

    def __init__(
        self,
        base_url: str,
        token: Optional[str] = None,
        enabled_tools: Optional[List[str]] = None,
        timeout: float = 90.0,
    ):
        headers = {"Authorization": f"Bearer {token}"} if token else None
        super().__init__(
            name="deploy",
            enabled_tools=enabled_tools or ["deploy", "status", "rollback"],
            timeout=timeout,
            url=base_url.rstrip("/") + "/mcp",
            headers=headers,
        )

    def available_capabilities(self) -> List[str]:
        return ["deploy", "status", "rollback", "logs"]


# ---------------------------------------------------------------------------
# 预置注册表（便于按名装配）
# ---------------------------------------------------------------------------
_PRESET_FACTORIES = {
    "browser": BrowserMCP,
    "terminal": TerminalMCP,
    "deploy": DeployMCP,
}


def build_preset(kind: str, **kwargs: Any) -> MCPPreset:
    """按类型名构造预置。

    Args:
        kind: browser / terminal / deploy。
        kwargs: 透传给对应预置构造器。

    Returns:
        预置实例。
    """
    if kind not in _PRESET_FACTORIES:
        raise ValueError(f"未知 MCP 预置类型: {kind}（可选: {list(_PRESET_FACTORIES)}）")
    return _PRESET_FACTORIES[kind](**kwargs)


def list_presets() -> List[str]:
    """列出全部预置类型。"""
    return list(_PRESET_FACTORIES.keys())
