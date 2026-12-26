"""SmolVM-based code sandbox backend for YANZHITI04.

Runs untrusted code inside a hardware-isolated microVM powered by smolvm
(libkrun + libkrunfw, backed by Hypervisor.framework / KVM / WHP).

Why smolvm over the platform-native sandboxes:
  * Independent guest kernel -> strongest isolation boundary (Docker-level
    speed, VMware-level isolation). Credentials and host files are invisible
    to the VM by default.
  * Network is OFF unless explicitly enabled, and even when enabled only
    hosts listed in ``network_allow`` are reachable (``--allow-host``).
  * Sub-second cold start (~200ms VM boot) and elastic memory (virtio
    balloon), so per-task microVMs are cheap.

CLI surface used (smolvm >= 1.8):
  smolvm machine run [opts] -- <command...>
    --image <ref|dir>        OCI image ref OR a local unpacked rootfs dir
    --net                    enable networking (default: off)
    --allow-host <host>      allowlist egress host (repeatable; TCP/UDP only)
    --cpus <n>               vCPU count
    --mem <n>                memory limit in MiB
    --mount <host:guest[:ro]>  read-only host bind (`:ro`)
    --secret-env <NAME>      forwards a *host* env var into the VM (value is
                              ignored by smolvm). We instead inline `export
                              NAME='VAL';` into the command for reliable secret
                              injection (see _build_command).
    -- <command...>          command to run inside the VM

See docs/smolvm-sandbox-comparison.md for the full evaluation.
"""

from __future__ import annotations

import shutil
import subprocess
from typing import List

from .config import ExecutionResult, SandboxConfig


def probe_smolvm_sandbox() -> "SandboxCapability":  # type: ignore[name-defined]
    """Probe whether the ``smolvm`` CLI is available and usable.

    Returns a SandboxCapability describing support. Imported lazily by
    ``config.probe_sandbox_support``.
    """
    from .config import SandboxCapability, SandboxMode

    binary = shutil.which("smolvm")
    if not binary:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.SMOLVM,
            reason="smolvm CLI not found on PATH",
        )

    try:
        proc = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError) as e:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.SMOLVM,
            reason=f"smolvm --version failed: {e}",
        )

    if proc.returncode != 0:
        return SandboxCapability(
            supported=False,
            mode=SandboxMode.SMOLVM,
            reason=f"smolvm --version exited {proc.returncode}: "
            f"{proc.stderr.strip()}",
        )

    version = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else "unknown"
    return SandboxCapability(
        supported=True,
        mode=SandboxMode.SMOLVM,
        reason=f"smolvm available ({version})",
    )


def _shell_quote(value: str) -> str:
    """Single-quote a string for safe shell interpolation inside sh -c."""
    return "'" + value.replace("'", "'\\''") + "'"


def _resolve_image(config: SandboxConfig) -> str:
    """Pick the smolvm image source.

    Priority:
      1. ``platform_hints["image"]`` (explicit override, e.g. a local rootfs
         dir or a private OCI ref).
      2. ``platform_hints["smolvm_image"]`` (alias).
      3. Fallback to a small, universally available OCI image.
    """
    hints = config.platform_hints or {}
    image = hints.get("image") or hints.get("smolvm_image")
    if image:
        return image
    # Default to alpine; replace with your internal registry if Docker Hub is
    # unreachable in your environment (see PoC notes in the comparison doc).
    return hints.get("default_image", "alpine:latest")


class SmolVMSandbox:
    """Sandbox backend that executes code inside a smolvm microVM.

    This is a thin, safe-by-default wrapper: networking is disabled unless
    ``network_allow`` is non-empty, egress is restricted to an allowlist, and
    no host directory is mounted writable.
    """

    def __init__(self, config: SandboxConfig):
        self.config = config
        self._binary = shutil.which("smolvm")
        if not self._binary:
            raise RuntimeError(
                "smolvm CLI not found on PATH; cannot create SmolVMSandbox"
            )

    # -- internal helpers ---------------------------------------------------

    def _build_command(self, code: str) -> List[str]:
        cfg = self.config
        cmd: List[str] = [self._binary, "machine", "run"]

        # Image: explicit rootfs dir or OCI ref.
        cmd += ["--image", _resolve_image(cfg)]

        # Resource limits.
        if cfg.max_memory_mb:
            cmd += ["--mem", str(cfg.max_memory_mb)]
        if cfg.max_processes:
            # smolvm has no direct process cap; map to vCPUs as a soft proxy.
            cmd += ["--cpus", str(max(1, cfg.max_processes))]

        # Networking: OFF by default. Only enable when an allowlist exists.
        allow = cfg.network_allow or []
        if allow and allow != ["*"]:
            cmd += ["--net"]
            for host in allow:
                # Strip scheme/port; smolvm allowlist is host-based.
                host = host.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0]
                if host and host != "*":
                    cmd += ["--allow-host", host]
        # Note: network_allow == ["*"] is intentionally NOT honored — smolvm
        # has no "allow all egress" flag, and we keep the safe default (off).

        # Mounts: YANZHITI04's MountSpec exposes a single `path` (no separate
        # host/guest split), so we bind it into the VM at the same absolute
        # path. Always read-only inside the VM — the VM is already isolated
        # from the host, and we never grant write-back to the host FS.
        for m in cfg.mounts:
            mode = "ro" if not getattr(m, "writable", False) else "ro"
            cmd += ["--mount", f"{m.path}:{m.path}:{mode}"]

        # Credentials / env injection.
        # smolvm's --secret-env forwards an *existing host* environment
        # variable into the VM and ignores any inline value (it errors with
        # "env_unset" when the var is not already in the host process env).
        # Since the VM is fully isolated from the host, the simplest and most
        # reliable approach is to inline `export NAME=VALUE` at the front of
        # the in-VM command. Values never touch the host filesystem or argv
        # persistence in a way visible outside the VM.
        prefix = ""
        if cfg.env_mode == "inject" and cfg.env_vars:
            for name, val in cfg.env_vars.items():
                # Quote the value for the shell; names are identifier-safe.
                prefix += f"export {name}={_shell_quote(val)}; "

        # Command to run inside the VM: execute the code via the shell.
        inner = f"{prefix}{code}" if prefix else code
        cmd += ["--", "sh", "-c", inner]
        return cmd

    # -- public API ---------------------------------------------------------

    async def execute(
        self,
        code: str,
        cwd: Optional[str] = None,
    ) -> ExecutionResult:
        """Execute ``code`` (a shell script) inside the microVM.

        Async to match the agent tool layer's ``await sandbox.execute(...)``
        contract. The blocking ``subprocess.run`` is offloaded to a thread so
        the event loop stays responsive, and a timeout is enforced via
        ``asyncio.wait_for``.
        """
        import asyncio
        import time

        cmd = self._build_command(code)
        # Let the subprocess layer own the timeout so that a command that hangs
        # is reported as `timed_out` (via subprocess.TimeoutExpired) rather than
        # a generic launch failure. The wait_for window is kept slightly larger
        # so the subprocess timeout always fires first.
        deadline = self.config.timeout_seconds + 5
        t0 = time.monotonic()
        try:
            proc = await asyncio.wait_for(
                asyncio.to_thread(
                    subprocess.run,
                    cmd,
                    capture_output=True,
                    text=True,
                    cwd=cwd,
                    timeout=deadline,
                ),
                timeout=deadline,
            )
            timed_out = False
        except asyncio.TimeoutError:
            dur = int((time.monotonic() - t0) * 1000)
            return ExecutionResult(
                exit_code=-1,
                stdout="",
                stderr=f"Execution timed out after {self.config.timeout_seconds}s",
                timed_out=True,
                duration_ms=dur,
            )
        except subprocess.TimeoutExpired:
            dur = int((time.monotonic() - t0) * 1000)
            return ExecutionResult(
                exit_code=-1,
                stdout="",
                stderr=f"Execution timed out after {self.config.timeout_seconds}s",
                timed_out=True,
                duration_ms=dur,
            )
        except (subprocess.SubprocessError, OSError) as e:
            dur = int((time.monotonic() - t0) * 1000)
            return ExecutionResult(
                exit_code=-1,
                stdout="",
                stderr=f"Failed to launch smolvm: {e}",
                duration_ms=dur,
            )

        dur = int((time.monotonic() - t0) * 1000)
        return ExecutionResult(
            exit_code=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            timed_out=False,
            duration_ms=dur,
        )

    def cleanup(self) -> None:
        """Ephemeral ``machine run`` needs no cleanup; placeholder for API symmetry."""
        return None

    # async context-manager protocol so the backend works with
    # ``async with create_sandbox(config) as sandbox`` used by the agent
    # tool layer (e.g. agents/tools/shell.py::_execute_in_sandbox).
    async def __aenter__(self) -> "SmolVMSandbox":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.cleanup()
