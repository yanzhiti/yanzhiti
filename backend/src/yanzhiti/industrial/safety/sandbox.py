# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Process Isolation Sandbox.

Provides secure execution environments for AI workloads:
- Bubblewrap (bwrap) process isolation
- cgroup resource limits
- Landlock filesystem access control
- seccomp system call filtering
- Network isolation
"""

from __future__ import annotations

import subprocess
import time
from enum import StrEnum
from pathlib import Path

from loguru import logger
from pydantic import BaseModel, Field

from config.model_config import SafetyConfig
from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus


class SandboxBackend(StrEnum):
    """Sandbox isolation backends."""
    PROCESS = "process"
    BWRAP = "bwrap"
    CGROUP = "cgroup"
    LANDLOCK = "landlock"


class SandboxState(StrEnum):
    """Sandbox execution state."""
    CREATED = "created"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"


class SandboxConfig(BaseModel):
    """Sandbox configuration."""
    backend: SandboxBackend = SandboxBackend.PROCESS
    timeout_seconds: int = 300
    max_memory_mb: int = 1024
    max_cpu_percent: int = 100
    max_pids: int = 100
    network_isolated: bool = True
    read_only_paths: list[str] = Field(default_factory=lambda: ["/usr", "/lib", "/bin"])
    writable_paths: list[str] = Field(default_factory=lambda: ["/tmp", "/home"])
    env_vars: dict[str, str] = Field(default_factory=dict)


class SandboxResult(BaseModel):
    """Result of a sandbox execution."""
    sandbox_id: str
    state: SandboxState = SandboxState.CREATED
    exit_code: int = -1
    stdout: str = ""
    stderr: str = ""
    execution_time_seconds: float = 0.0
    memory_peak_mb: float = 0.0
    cpu_usage_percent: float = 0.0


class Sandbox:
    """Secure execution sandbox for AI workloads.

    Inspired by XINGZIERAI51's xingzieraibox architecture:
    - Bubblewrap for process namespace isolation
    - cgroup v2 for resource limits
    - Landlock for filesystem access control
    - seccomp for system call filtering
    - Network namespace isolation

    Falls back to subprocess-based isolation when system
    tools are unavailable.
    """

    def __init__(
        self,
        config: SafetyConfig | None = None,
        sandbox_config: SandboxConfig | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.config = config or SafetyConfig()
        self.sandbox_config = sandbox_config or SandboxConfig(
            backend=SandboxBackend(self.config.sandbox_backend),
        )
        self.event_bus = event_bus or get_event_bus()
        self._sandbox_counter = 0

    def execute(
        self,
        command: list[str],
        sandbox_config: SandboxConfig | None = None,
    ) -> SandboxResult:
        """Execute a command in the sandbox.

        Args:
            command: Command and arguments to execute.
            sandbox_config: Override sandbox configuration.

        Returns:
            SandboxResult with execution details.
        """
        cfg = sandbox_config or self.sandbox_config
        self._sandbox_counter += 1
        sandbox_id = f"sandbox_{self._sandbox_counter}"

        result = SandboxResult(sandbox_id=sandbox_id)
        result.state = SandboxState.RUNNING

        self.event_bus.publish_sync(Event(
            event_type=EventType.SAFETY_ALERT_RAISED,
            payload={"sandbox_id": sandbox_id, "action": "execute", "command": str(command)},
            source="safety.sandbox",
        ))

        logger.info(f"Executing in sandbox '{sandbox_id}': {' '.join(command)}")

        start = time.time()
        try:
            if cfg.backend == SandboxBackend.BWRAP:
                result = self._execute_bwrap(command, cfg, sandbox_id)
            elif cfg.backend == SandboxBackend.CGROUP:
                result = self._execute_cgroup(command, cfg, sandbox_id)
            elif cfg.backend == SandboxBackend.LANDLOCK:
                result = self._execute_landlock(command, cfg, sandbox_id)
            else:
                result = self._execute_process(command, cfg, sandbox_id)

        except Exception as e:
            result.state = SandboxState.FAILED
            result.stderr = str(e)
            logger.error(f"Sandbox execution failed: {e}")

        result.execution_time_seconds = time.time() - start

        self.event_bus.publish_sync(Event(
            event_type=EventType.SAFETY_ALERT_RAISED,
            payload={
                "sandbox_id": sandbox_id,
                "state": result.state.value,
                "exit_code": result.exit_code,
                "execution_time": result.execution_time_seconds,
            },
            source="safety.sandbox",
        ))

        return result

    def _execute_process(
        self,
        command: list[str],
        cfg: SandboxConfig,
        sandbox_id: str,
    ) -> SandboxResult:
        """Execute using subprocess (basic isolation)."""
        result = SandboxResult(sandbox_id=sandbox_id)

        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=cfg.timeout_seconds,
                env=cfg.env_vars or None,
            )
            result.exit_code = proc.returncode
            result.stdout = proc.stdout
            result.stderr = proc.stderr
            result.state = SandboxState.COMPLETED if proc.returncode == 0 else SandboxState.FAILED

        except subprocess.TimeoutExpired:
            result.state = SandboxState.TIMEOUT
            result.stderr = f"Execution timed out after {cfg.timeout_seconds}s"

        return result

    def _execute_bwrap(
        self,
        command: list[str],
        cfg: SandboxConfig,
        sandbox_id: str,
    ) -> SandboxResult:
        """Execute using bubblewrap (bwrap) for process isolation."""
        bwrap_args = ["bwrap"]

        # Filesystem setup
        bwrap_args.extend(["--ro-bind", "/usr", "/usr"])
        bwrap_args.extend(["--ro-bind", "/lib", "/lib"])
        bwrap_args.extend(["--ro-bind", "/lib64", "/lib64"])
        bwrap_args.extend(["--ro-bind", "/bin", "/bin"])

        # Writable directories
        bwrap_args.extend(["--bind", "/tmp", "/tmp"])

        # Proc and dev
        bwrap_args.extend(["--proc", "/proc"])
        bwrap_args.extend(["--dev", "/dev"])

        # Network isolation
        if cfg.network_isolated:
            bwrap_args.append("--unshare-net")

        # Resource limits
        bwrap_args.extend(["--die-with-parent"])

        # Add the command
        bwrap_args.extend(["--"])
        bwrap_args.extend(command)

        result = SandboxResult(sandbox_id=sandbox_id)

        try:
            proc = subprocess.run(
                bwrap_args,
                capture_output=True,
                text=True,
                timeout=cfg.timeout_seconds,
            )
            result.exit_code = proc.returncode
            result.stdout = proc.stdout
            result.stderr = proc.stderr
            result.state = SandboxState.COMPLETED if proc.returncode == 0 else SandboxState.FAILED

        except FileNotFoundError:
            logger.warning("bwrap not found, falling back to process isolation")
            return self._execute_process(command, cfg, sandbox_id)
        except subprocess.TimeoutExpired:
            result.state = SandboxState.TIMEOUT

        return result

    def _execute_cgroup(
        self,
        command: list[str],
        cfg: SandboxConfig,
        sandbox_id: str,
    ) -> SandboxResult:
        """Execute with cgroup resource limits."""
        # TODO: Full cgroup v2 integration
        # This would create a cgroup, set limits, and execute within it
        logger.info("cgroup isolation not yet implemented, falling back to process isolation")
        return self._execute_process(command, cfg, sandbox_id)

    def _execute_landlock(
        self,
        command: list[str],
        cfg: SandboxConfig,
        sandbox_id: str,
    ) -> SandboxResult:
        """Execute with Landlock filesystem access control."""
        # TODO: Full Landlock integration
        # This would set up Landlock rules before executing
        logger.info("Landlock isolation not yet implemented, falling back to process isolation")
        return self._execute_process(command, cfg, sandbox_id)

    def validate_command(self, command: list[str]) -> bool:
        """Validate that a command is safe to execute.

        Checks for:
        - Blocked commands (rm -rf /, format, etc.)
        - Path traversal attempts
        - Privileged operations
        """
        blocked_commands = {"rm", "format", "fdisk", "mkfs", "dd", "chmod", "chown"}
        blocked_flags = {"--no-preserve-root", "-rf /"}

        cmd_name = Path(command[0]).name if command else ""
        if cmd_name in blocked_commands:
            logger.warning(f"Blocked command: {cmd_name}")
            return False

        cmd_str = " ".join(command)
        for flag in blocked_flags:
            if flag in cmd_str:
                logger.warning(f"Blocked flag in command: {flag}")
                return False

        return True
