# -*- coding: utf-8 -*-
"""Docker/OCI 容器沙箱（对标 DeerFlow 2.0 的 Docker 沙箱——"给 Agent 一台完整
电脑"）。

在现有轻量隔离（SEATBELT/BUBBLEWRAP/LANDLOCK）之外，新增 ``SandboxMode.DOCKER``：
高风险工具（编译器、浏览器自动化、包安装、文件清理等）可在真实 OCI 容器中执行，
实现内核级隔离 + 干净环境 + 可丢弃可重建。

设计约束（与仓库既有 sandbox 对齐）：
- 复用 ``LocalSandbox`` 基类（execute/async execute 接口）。
- 零强依赖：``shutil.which("docker")`` 探测，不可用时 ``probe`` 返回 unsupported，
  工厂回退到 NONE——绝不让 docker 缺失拖垮启动。
- 容器镜像默认 ``python:3.11-slim``（可配 ``YANZHITI_DOCKER_SANDBOX_IMAGE``）；
  工作区目录只读挂载，写路径经 ``/workspace`` 挂载（writable mount）。
- 超时/资源限制由 docker run 的 ``--memory`` / ``timeout`` 参数承担。

用法::

    from .config import SandboxConfig, SandboxMode
    from .docker_sandbox import DockerSandbox, probe_docker_sandbox

    cap = probe_docker_sandbox()
    if cap.supported:
        config = SandboxConfig(
            mode=SandboxMode.DOCKER,
            workspace_dir="/path/to/project",
            mounts=[MountSpec(path="/path/to/project", writable=True)],
            timeout_seconds=60,
        )
        async with DockerSandbox(config) as sb:
            result = await sb.execute("python -m pytest -q")
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import Any

from .config import (
    ExecutionResult,
    MountSpec,
    SandboxCapability,
    SandboxConfig,
    SandboxMode,
)
from .local_sandbox import LocalSandbox

logger = logging.getLogger(__name__)

# 默认镜像（可被环境覆盖）
_DEFAULT_IMAGE = os.environ.get(
    "YANZHITI_DOCKER_SANDBOX_IMAGE", "python:3.11-slim"
)
# 容器内工作区路径
_CONTAINER_WORKSPACE = "/workspace"
# 是否启用 docker 沙箱（总开关）
_ENABLED = os.environ.get("YANZHITI_DOCKER_SANDBOX_ENABLED", "1").lower() in (
    "1", "true", "yes",
)


def probe_docker_sandbox() -> SandboxCapability:
    """探测本机 Docker 是否可用（docker CLI + daemon 可达）。"""
    if not _ENABLED:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.NONE,
            reason="YANZHITI_DOCKER_SANDBOX_ENABLED disabled",
        )
    docker = shutil.which("docker")
    if not docker:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.NONE,
            reason="docker CLI not found on PATH",
        )
    try:
        result = subprocess.run(  # noqa: S603
            [docker, "info"],
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired) as e:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.NONE,
            reason=f"docker info failed: {e}",
        )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", errors="replace")
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.NONE,
            reason=f"docker daemon unreachable: {stderr[:200]}",
        )
    return SandboxCapability(
        supported=True,
        mode=SandboxMode.DOCKER,
        reason=f"docker available (image={_DEFAULT_IMAGE})",
    )


class DockerSandbox(LocalSandbox):
    """基于 ``docker run`` 的 OCI 容器沙箱。"""

    def __init__(self, config: SandboxConfig) -> None:
        super().__init__(config)
        self.image = _DEFAULT_IMAGE
        self.workspace_dir = config.workspace_dir

    # -- 镜像管理 ------------------------------------------------------
    def ensure_image(self) -> None:
        """确保镜像存在（不存在则 pull）。"""
        if shutil.which("docker") is None:
            raise RuntimeError("docker CLI not found")
        result = subprocess.run(  # noqa: S603
            ["docker", "image", "inspect", self.image],
            capture_output=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            logger.info(
                "[DockerSandbox] pulling image %s ...", self.image
            )
            subprocess.run(  # noqa: S603
                ["docker", "pull", self.image],
                capture_output=True,
                timeout=600,
                check=False,
            )

    # -- 内部：构造 docker run 命令行 ----------------------------------
    def _build_run_command(self, command: str) -> list[str]:
        cmd: list[str] = ["docker", "run", "--rm"]
        cmd += ["--network", "none"]  # 默认禁网；需要联网的工具显式放开
        if self.config.network_allow and "*" in self.config.network_allow:
            cmd.remove("--network")
            cmd += ["--network", "bridge"]
        if self.config.max_memory_mb:
            cmd += ["--memory", f"{self.config.max_memory_mb}m"]
        cmd += ["--workdir", _CONTAINER_WORKSPACE]
        # 挂载：writable mount → rw；其余只读
        mounted = False
        for m in self.config.mounts:
            if m.writable:
                cmd += ["-v", f"{m.path}:{_CONTAINER_WORKSPACE}"]
                mounted = True
            else:
                cmd += ["-v", f"{m.path}:{_CONTAINER_WORKSPACE}:ro"]
        if not mounted:
            # 无显式挂载：把 workspace_dir 挂为工作区（rw）
            cmd += ["-v", f"{self.workspace_dir}:{_CONTAINER_WORKSPACE}"]
        for k, v in self.config.env_vars.items():
            cmd += ["-e", f"{k}={v}"]
        cmd += [self.image, "/bin/sh", "-c", command]
        return cmd

    # -- 执行 ----------------------------------------------------------
    def _run_sync(self, command: str) -> ExecutionResult:
        """在容器内执行命令（同步；被 async execute 经线程池调用）。"""
        import time

        started = time.monotonic()
        try:
            self.ensure_image()
        except Exception as e:  # 镜像拉取失败 → 降级返回错误
            return ExecutionResult(
                exit_code=-1,
                stdout="",
                stderr=f"DockerSandbox image prepare failed: {e}",
                duration_ms=int((time.monotonic() - started) * 1000),
                sandbox_violation=None,
            )
        run_cmd = self._build_run_command(command)
        try:
            proc = subprocess.run(  # noqa: S603
                run_cmd,
                capture_output=True,
                timeout=self.config.timeout_seconds or 30,
                check=False,
            )
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            return ExecutionResult(
                exit_code=-1,
                stdout="",
                stderr="docker run timed out",
                timed_out=True,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        return ExecutionResult(
            exit_code=proc.returncode,
            stdout=proc.stdout.decode("utf-8", errors="replace"),
            stderr=proc.stderr.decode("utf-8", errors="replace"),
            timed_out=timed_out,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    async def execute(
        self,
        cmd: str,
        cwd: str | None = None,
    ) -> ExecutionResult:
        """容器内执行（异步；线程池桥接避免阻塞事件循环）。"""
        import asyncio

        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, self._run_sync, cmd)


__all__ = [
    "DockerSandbox",
    "probe_docker_sandbox",
]
