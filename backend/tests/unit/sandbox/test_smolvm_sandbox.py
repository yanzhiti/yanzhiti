# -*- coding: utf-8 -*-
# pylint: disable=protected-access,unused-argument
"""Unit tests for the smolvm microVM sandbox backend.

These tests cover command construction, the probe, and (when the ``smolvm``
CLI is actually installed) a live integration path. The live tests are
skipped automatically on machines without smolvm, so the suite stays green in
CI.
"""

from __future__ import annotations

import shutil
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from yanzhiti.sandbox import (
    MountSpec,
    SandboxConfig,
    SandboxMode,
    create_sandbox,
    probe_sandbox_support,
)
from yanzhiti.sandbox.config import SandboxCapability
from yanzhiti.sandbox.smolvm_sandbox import (
    SmolVMSandbox,
    _shell_quote,
    probe_smolvm_sandbox,
)

HAS_SMOLVM = shutil.which("smolvm") is not None


def _make_sandbox(config: SandboxConfig) -> SmolVMSandbox:
    """构造 SmolVMSandbox，但不要求本机真装了 smolvm。

    ``SmolVMSandbox.__init__`` 找不到 CLI 会直接 RuntimeError，于是「只验
    ``_build_command`` 拼参 / ``execute`` 的子进程行为」这些纯单测在没装 CLI 的
    机器上全部变红（本机即如此）。这里只把 ``shutil.which`` 打桩，构造出来的
    对象照常走全部真实逻辑。
    """
    with patch(
        "yanzhiti.sandbox.smolvm_sandbox.shutil.which",
        return_value="/usr/bin/smolvm",
    ):
        return SmolVMSandbox(config)


# ============================================================================
# _shell_quote()
# ============================================================================

class TestShellQuote:
    def test_no_special_chars(self):
        assert _shell_quote("abc123") == "'abc123'"

    def test_single_quote_escaped(self):
        assert _shell_quote("it's") == "'it'\\''s'"


# ============================================================================
# _build_command() — argument generation
# ============================================================================

class TestBuildCommand:
    def _sb(self, **kwargs) -> SmolVMSandbox:
        defaults = {
            "mode": SandboxMode.SMOLVM,
            "workspace_dir": "/tmp/ws",
            "platform_hints": {"image": "alpine:latest"},
        }
        defaults.update(kwargs)
        return _make_sandbox(SandboxConfig(**defaults))

    def test_defaults_no_net_and_image(self):
        sb = self._sb()
        cmd = sb._build_command("echo hi")
        assert "machine" in cmd and "run" in cmd
        assert "--image" in cmd
        assert "alpine:latest" in cmd
        # Network must stay OFF by default.
        assert "--net" not in cmd
        assert "--allow-host" not in cmd
        # Command tail must be: -- sh -c <code>
        dash = cmd.index("--")
        assert cmd[dash:] == ["--", "sh", "-c", "echo hi"]

    def test_allowlist_enables_net_and_allow_host(self):
        sb = self._sb(network_allow=["example.com", "api.foo.com"])
        cmd = sb._build_command("echo hi")
        assert "--net" in cmd
        idx = cmd.index("--allow-host")
        assert cmd[idx + 1] == "example.com"
        assert "api.foo.com" in cmd

    def test_wildcard_allowlist_stays_off(self):
        # smolvm has no "allow all egress" flag; ["*"] must NOT open the net.
        sb = self._sb(network_allow=["*"])
        cmd = sb._build_command("echo hi")
        assert "--net" not in cmd

    def test_resource_limits(self):
        sb = self._sb(max_memory_mb=512, max_processes=2)
        cmd = sb._build_command("echo hi")
        assert "--mem" in cmd
        assert "512" in cmd
        assert "--cpus" in cmd
        assert "2" in cmd

    def test_mounts_are_read_only(self):
        sb = self._sb(
            mounts=[MountSpec(path="/tmp/ws", writable=True)]
        )
        cmd = sb._build_command("echo hi")
        idx = cmd.index("--mount")
        # Even when caller asks writable=True, we force :ro inside the VM.
        assert cmd[idx + 1].endswith(":ro")

    def test_env_injected_inline(self):
        sb = self._sb(env_vars={"TOKEN": "secret-value"})
        cmd = sb._build_command("echo hi")
        inner = cmd[-1]
        assert "export TOKEN='secret-value';" in inner
        # The value must NOT appear as a --secret-env arg.
        assert "--secret-env" not in cmd


# ============================================================================
# probe_smolvm_sandbox()
# ============================================================================

class TestProbe:
    def test_no_binary(self):
        with patch("yanzhiti.sandbox.smolvm_sandbox.shutil.which", return_value=None):
            cap = probe_smolvm_sandbox()
        assert isinstance(cap, SandboxCapability)
        assert cap.supported is False
        assert cap.mode == SandboxMode.SMOLVM

    def test_with_binary(self):
        fake = MagicMock()
        fake.returncode = 0
        fake.stdout = "smolvm 1.8.2\n"
        fake.stderr = ""
        with patch(
            "yanzhiti.sandbox.smolvm_sandbox.shutil.which", return_value="/usr/bin/smolvm"
        ), patch(
            "yanzhiti.sandbox.smolvm_sandbox.subprocess.run", return_value=fake
        ):
            cap = probe_smolvm_sandbox()
        assert cap.supported is True
        assert "1.8.2" in cap.reason


# ============================================================================
# execute()
# ============================================================================

class TestExecute:
    def _sb(self) -> SmolVMSandbox:
        return _make_sandbox(
            SandboxConfig(
                mode=SandboxMode.SMOLVM,
                workspace_dir="/tmp/ws",
                platform_hints={"image": "alpine:latest"},
            )
        )

    async def test_success(self):
        fake = MagicMock()
        fake.returncode = 0
        fake.stdout = "ok"
        fake.stderr = ""
        sb = self._sb()
        with patch(
            "yanzhiti.sandbox.smolvm_sandbox.subprocess.run", return_value=fake
        ):
            res = await sb.execute("echo ok")
        assert res.exit_code == 0
        assert res.stdout == "ok"
        assert res.timed_out is False

    async def test_timeout(self):
        sb = self._sb()
        with patch(
            "yanzhiti.sandbox.smolvm_sandbox.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="x", timeout=5),
        ):
            res = await sb.execute("sleep 99")
        assert res.timed_out is True
        assert res.exit_code == -1


# ============================================================================
# Live integration (only when smolvm is installed)
# ============================================================================

@pytest.mark.skipif(not HAS_SMOLVM, reason="smolvm CLI not installed")
class TestLiveIntegration:
    """End-to-end against a real smolvm microVM.

    Uses the locally-available rootfs that smolvm ships with, so it does not
    depend on Docker Hub reachability.
    """

    @staticmethod
    def _rootfs() -> str:
        import os

        cand = os.path.expanduser(
            "~/Library/Application Support/smolvm/agent-rootfs"
        )
        return cand if os.path.isdir(cand) else "alpine:latest"

    async def test_execute_in_vm(self):
        cfg = SandboxConfig(
            mode=SandboxMode.SMOLVM,
            workspace_dir="/tmp",
            platform_hints={"image": self._rootfs()},
            env_vars={"MY_SECRET": "topsecret123"},
            timeout_seconds=60,
        )
        async with create_sandbox(cfg) as sb:
            res = await sb.execute("echo hello; echo SECRET=$MY_SECRET")
        assert res.exit_code == 0
        assert "hello" in res.stdout
        assert "topsecret123" in res.stdout

    async def test_network_default_off(self):
        cfg = SandboxConfig(
            mode=SandboxMode.SMOLVM,
            workspace_dir="/tmp",
            platform_hints={"image": self._rootfs()},
            timeout_seconds=60,
        )
        async with create_sandbox(cfg) as sb:
            res = await sb.execute(
                "wget -q -O /dev/null https://example.com 2>/dev/null && echo OPEN || echo BLOCKED"
            )
        assert "BLOCKED" in res.stdout

    async def test_allowlist_egress(self):
        cfg = SandboxConfig(
            mode=SandboxMode.SMOLVM,
            workspace_dir="/tmp",
            platform_hints={"image": self._rootfs()},
            network_allow=["example.com"],
            timeout_seconds=60,
        )
        async with create_sandbox(cfg) as sb:
            ok = await sb.execute(
                "wget -q -O /dev/null https://example.com 2>/dev/null && echo OK || echo NO"
            )
            leak = await sb.execute(
                "wget -q -O /dev/null https://github.com 2>/dev/null && echo LEAK || echo BLOCK"
            )
        assert "OK" in ok.stdout
        assert "BLOCK" in leak.stdout
