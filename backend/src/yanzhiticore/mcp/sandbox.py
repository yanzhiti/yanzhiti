# -*- coding: utf-8 -*-
"""云端执行沙箱（补齐 Grok 式"云端电脑"短板，对标其云端虚拟机能力）.

设计目标（来自竞品对比报告结论"唯一结构性短板：原生云端执行环境"）：
  以 ``presets.py`` 的 BrowserMCP / TerminalMCP / DeployMCP 为接口，提供
  一个 *安全优先* 的执行沙箱，使 YanZhiTi 能"替用户跑完整工作流"
  （浏览器操作 + 受限 shell + 部署），而不是只做文本推理。

安全原则（YanZhiTi 私有化、可信优先）：
  1. 隔离：默认容器内运行（Docker），开发期可降级为本地受限进程。
  2. 资源限制：CPU/内存/进程数/磁盘配额受控，防失控。
  3. 网络策略：可配置允许域名白名单，默认禁止出网（最小暴露）。
  4. 自动清理：上下文退出即销毁容器/进程，不留痕。
  5. 审计：每一步执行落入 ExecutionTrace，可回放与审视。

两种后端：
  - ``LocalBackend`` : 直接起本地 MCP server 进程（无隔离，仅开发用）。
  - ``DockerBackend``: 起容器运行 server（推荐，生产隔离）。
  - ``OpenSandbox``  : 阿里 OpenSandbox（K8s/Docker 双运行时，CNCF Landscape，
    生产级，自带代码解释器+浏览器自动化，**私有化首选**）。

高层封装 ``CloudExecSandbox``：
  - 同时拉起 browser + terminal 两个预置 client（LOCAL/DOCKER 后端）；
  - 或经 OpenSandbox SDK 直接执行代码/浏览器（OPENSANDBOX 后端）；
  - 暴露 ``run_workflow(steps)``：按步骤序列执行（每步可选 browser/terminal），
    支持"导航→填表→提交→校验"这类端到端工作流；
  - 全程在沙箱中，落审计 trace。

注意：本模块只产出 *编排与启动器*，具体 server 二进制（mcp-server-playwright
等）需部署方提供；OpenSandbox 后端需 ``pip install opensandbox``。缺失时清晰报错。
"""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class SandboxBackend(str, Enum):
    """沙箱后端类型."""

    LOCAL = "local"            # 本地进程（无隔离，开发用）
    DOCKER = "docker"          # Docker 容器（隔离，生产推荐）
    OPENSANDBOX = "opensandbox"  # 阿里 OpenSandbox（K8s/Docker 双运行时，生产级，推荐）


@dataclass
class SandboxPolicy:
    """沙箱资源/网络安全策略."""

    cpus: float = 1.0
    memory_mb: int = 1024
    pids_limit: int = 256
    network_allowed: List[str] = field(default_factory=list)  # 域名白名单；空=禁出网
    workdir: str = "/workspace"
    auto_cleanup: bool = True


# ---------------------------------------------------------------------------
# 执行轨迹（审计）
# ---------------------------------------------------------------------------
@dataclass
class ExecutionStep:
    step: int
    channel: str          # browser / terminal / deploy
    action: str
    args: dict
    ok: bool
    output: str = ""
    error: str = ""
    ts: float = field(default_factory=time.time)


class ExecutionTrace:
    """执行轨迹 —— 可回放、可审计。"""

    def __init__(self) -> None:
        self.steps: List[ExecutionStep] = []

    def record(self, step: ExecutionStep) -> None:
        self.steps.append(step)
        logger.info("[sandbox] step%d %s/%s ok=%s", step.step, step.channel, step.action, step.ok)

    def to_json(self) -> str:
        return json.dumps([vars(s) for s in self.steps], ensure_ascii=False, indent=2)

    def ok_count(self) -> int:
        return sum(1 for s in self.steps if s.ok)


# ---------------------------------------------------------------------------
# 沙箱启动器（后端）
# ---------------------------------------------------------------------------
class SandboxLauncher:
    """沙箱启动器 —— 负责把 MCP server 跑在隔离环境里。"""

    def __init__(self, backend: SandboxBackend, policy: Optional[SandboxPolicy] = None):
        self.backend = backend
        self.policy = policy or SandboxPolicy()
        self._container_id: Optional[str] = None

    def _build_docker_run(self, image: str, command: str) -> List[str]:
        p = self.policy
        allowed = " ".join(f"--add-host={d}:0.0.0.0" for d in p.network_allowed) if p.network_allowed else "--network=none"
        return [
            "docker", "run", "-d", "--rm",
            f"--cpus={p.cpus}",
            f"--memory={p.memory_mb}m",
            f"--pids-limit={p.pids_limit}",
            "-v", f"{p.workdir}:/workspace",
            allowed,
            image, "sh", "-c", command,
        ]

    def launch(self, image: str, command: str) -> str:
        """启动沙箱，返回句柄（容器 id / 'local' / OpenSandbox 句柄）。

        Args:
            image: Docker 镜像名（DOCKER 后端）或 OpenSandbox 镜像标签。
            command: 容器内启动 MCP server 的命令（LOCAL/DOCKER 用）。

        Returns:
            句柄字符串。
        """
        if self.backend == SandboxBackend.OPENSANDBOX:
            # 对接阿里 OpenSandbox（K8s/Docker 双运行时，生产级）。
            # 由 CloudExecSandbox 经 opensandbox SDK 建立会话，此处仅占位校验。
            try:
                import opensandbox  # noqa: F401 - 确认 SDK 可用
            except ImportError:
                raise RuntimeError(
                    "未安装 opensandbox SDK：pip install opensandbox。"
                    "OpenSandbox 提供 Python/Java/JS/C# SDK，支持浏览器自动化与代码执行。"
                )
            logger.info("[sandbox] opensandbox backend selected (image=%s)", image)
            return f"opensandbox:{image}"
        if self.backend == SandboxBackend.DOCKER:
            if shutil.which("docker") is None:
                raise RuntimeError("未找到 docker，无法使用 DOCKER 后端；请改用 LOCAL 或安装 docker。")
            args = self._build_docker_run(image, command)
            proc = subprocess.run(args, capture_output=True, text=True, check=True)
            self._container_id = proc.stdout.strip()
            logger.info("[sandbox] docker launched: %s", self._container_id[:12])
            return self._container_id
        # LOCAL：仅占位，实际 server 由 MCPClient 以 stdio 拉起
        logger.info("[sandbox] local backend (no isolation); server launched by MCPClient stdio")
        return "local"

    def cleanup(self) -> None:
        if self.backend == SandboxBackend.DOCKER and self._container_id and self.policy.auto_cleanup:
            subprocess.run(["docker", "stop", self._container_id], capture_output=True)
            logger.info("[sandbox] docker stopped: %s", self._container_id[:12])
            self._container_id = None
        # OPENSANDBOX 的清理由 CloudExecSandbox 经 SDK 上下文管理


# ---------------------------------------------------------------------------
# 高层：云端执行沙箱
# ---------------------------------------------------------------------------
class CloudExecSandbox:
    """云端执行沙箱 —— 组合 browser + terminal，跑端到端工作流。

    用法：
        sb = CloudExecSandbox(backend=SandboxBackend.LOCAL)
        await sb.start()
        trace = await sb.run_workflow([
            {"channel": "browser", "action": "navigate", "args": {"url": "https://x.com/login"}},
            {"channel": "browser", "action": "fill", "args": {"selector": "#user", "value": "..."}},
            {"channel": "terminal", "action": "execute", "args": {"command": "echo done"}},
        ])
        await sb.stop()
    """

    def __init__(
        self,
        backend: SandboxBackend = SandboxBackend.LOCAL,
        policy: Optional[SandboxPolicy] = None,
        headless: bool = True,
        image: str = "opensandbox/code-interpreter:v1.0.1",
    ):
        self._launcher = SandboxLauncher(backend, policy)
        self._backend = backend
        self._browser = None
        self._terminal = None
        self._deploy = None
        self._headless = headless
        self._image = image          # OpenSandbox 镜像标签
        self._osb = None             # OpenSandbox 会话句柄
        self._trace = ExecutionTrace()

    # ---- 生命周期 ------------------------------------------------------
    async def start(self) -> None:
        """拉起执行后端会话。

        - LOCAL/DOCKER：连 browser + terminal MCP client。
        - OPENSANDBOX：经 opensandbox SDK 建沙箱会话（自带代码解释器+浏览器）。
        """
        if self._backend == SandboxBackend.OPENSANDBOX:
            try:
                import opensandbox  # noqa: F401
            except ImportError:
                raise RuntimeError("未安装 opensandbox SDK：pip install opensandbox")
            loop = asyncio.get_event_loop()
            # SDK 同步，包到 executor 中建/销会话，统一为异步接口
            self._osb = await loop.run_in_executor(None, lambda: _create_osb(self._image))
            logger.info("[sandbox] opensandbox session created (image=%s)", self._image)
            return
        from .presets import BrowserMCP, TerminalMCP
        self._browser = BrowserMCP(headless=self._headless).to_client()
        self._terminal = TerminalMCP().to_client()
        await self._browser.connect()
        await self._terminal.connect()
        logger.info("[sandbox] browser+terminal MCP connected")

    async def stop(self) -> None:
        if self._backend == SandboxBackend.OPENSANDBOX and self._osb is not None:
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, lambda: _destroy_osb(self._osb))
            self._osb = None
            logger.info("[sandbox] opensandbox session destroyed")
            return
        if self._browser:
            await self._browser.close()
        if self._terminal:
            await self._terminal.close()
        self._launcher.cleanup()
        logger.info("[sandbox] stopped; trace ok=%d/%d", self._trace.ok_count(), len(self._trace.steps))

    @property
    def trace(self) -> ExecutionTrace:
        return self._trace

    # ---- 执行单步 ------------------------------------------------------
    async def _run_step(self, idx: int, spec: Dict[str, Any]) -> ExecutionStep:
        channel = spec.get("channel", "terminal")
        action = spec.get("action", "execute")
        args = spec.get("args", {})
        # OpenSandbox 后端：代码/命令直接走其 SDK（自带解释器+浏览器）
        if self._backend == SandboxBackend.OPENSANDBOX and self._osb is not None:
            return await self._osb_run(idx, channel, action, args)
        client = {"browser": self._browser, "terminal": self._terminal, "deploy": self._deploy}.get(channel)
        if client is None:
            return ExecutionStep(idx, channel, action, args, False, error=f"未知通道: {channel}")
        try:
            tool = await client.get_tool(action)
            result = await tool(**args)
            out = str(result)[:500]
            return ExecutionStep(idx, channel, action, args, True, output=out)
        except Exception as exc:  # noqa: BLE001
            return ExecutionStep(idx, channel, action, args, False, error=str(exc))

    async def _osb_run(self, idx: int, channel: str, action: str, args: dict) -> ExecutionStep:
        """经 OpenSandbox SDK 执行（代码解释器 + 浏览器自动化）。"""
        try:
            loop = asyncio.get_event_loop()
            if channel in ("terminal", "deploy"):
                cmd = args.get("command") or args.get("code") or ""
                exec_obj = await loop.run_in_executor(None, lambda: _osb_run_cmd(self._osb, cmd))
                out = _osb_stdout(exec_obj)
            elif channel == "browser":
                # OpenSandbox 预装 playwright，经命令驱动浏览器自动化
                url = args.get("url", "")
                py = (
                    "from playwright.sync_api import sync_playwright\n"
                    f"with sync_playwright() as p:\n"
                    f"  b=p.chromium.launch(headless={str(self._headless).lower()})\n"
                    f"  pg=b.new_page(); pg.goto('{url}'); print('TITLE:', pg.title())\n"
                )
                exec_obj = await loop.run_in_executor(None, lambda: _osb_run_cmd(self._osb, f"python -c {py!r}"))
                out = _osb_stdout(exec_obj)
            else:
                return ExecutionStep(idx, channel, action, args, False, error=f"未知通道: {channel}")
            return ExecutionStep(idx, channel, action, args, True, output=out[:500])
        except Exception as exc:  # noqa: BLE001
            return ExecutionStep(idx, channel, action, args, False, error=str(exc))

    async def run_workflow(self, steps: List[Dict[str, Any]]) -> ExecutionTrace:
        """顺序执行工作流步骤（每步可选通道）。

        Args:
            steps: 步骤列表，每项 {'channel','action','args'}。

        Returns:
            执行轨迹（含每步成败）。
        """
        for i, spec in enumerate(steps):
            step = await self._run_step(i, spec)
            self._trace.record(step)
            if not step.ok and spec.get("critical", False):
                logger.warning("[sandbox] critical step failed, abort workflow at %d", i)
                break
        return self._trace


def build_sandbox(
    backend: SandboxBackend = SandboxBackend.LOCAL,
    network_allowed: Optional[List[str]] = None,
    headless: bool = True,
    image: str = "opensandbox/code-interpreter:v1.0.1",
) -> CloudExecSandbox:
    """便捷构造器。"""
    policy = SandboxPolicy(network_allowed=network_allowed or [])
    return CloudExecSandbox(backend=backend, policy=policy, headless=headless, image=image)


# ---------------------------------------------------------------------------
# OpenSandbox SDK 适配层（薄封装，隔离第三方 SDK 差异）
# ---------------------------------------------------------------------------
def _create_osb(image: str):
    """经 opensandbox SDK 创建沙箱会话（同步，在 executor 中调用）。"""
    from opensandbox import Sandbox
    # OpenSandbox 支持 Docker/K8s 双运行时；此处用默认配置
    return Sandbox.create(image)


def _destroy_osb(handle) -> None:
    """销毁 OpenSandbox 会话。"""
    try:
        handle.kill()
    except Exception:  # noqa: BLE001
        pass


def _osb_run_cmd(handle, command: str):
    """在 OpenSandbox 中执行命令/代码，返回执行对象（含 stdout）。"""
    return handle.commands.run(command)


def _osb_stdout(exec_obj) -> str:
    """提取 OpenSandbox 执行对象的 stdout。"""
    if exec_obj is None:
        return ""
    if hasattr(exec_obj, "stdout"):
        return exec_obj.stdout
    if isinstance(exec_obj, dict):
        return exec_obj.get("stdout", "")
    return str(exec_obj)
