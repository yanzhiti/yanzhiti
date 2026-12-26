# -*- coding: utf-8 -*-
"""Tests for yanzhiti.agents.tools.mano_p.

Covers:
- mano_run_task: GUI automation task execution
- mano_stop_task: Stop current task
- mano_status: Check service status
- run_mano_cua: Subprocess execution wrapper
"""
# pylint: disable=protected-access,unused-argument

from unittest.mock import AsyncMock, MagicMock, patch
import subprocess

import pytest

from yanzhiti.agents.tools.mano_p import (
    run_mano_cua,
    mano_run_task,
    mano_stop_task,
    mano_status,
)


# ---------------------------------------------------------------------------
# run_mano_cua helper tests
# ---------------------------------------------------------------------------


class TestRunManoCua:
    """Tests for run_mano_cua subprocess wrapper."""

    @pytest.mark.asyncio
    async def test_successful_execution(self):
        """Test successful command execution."""
        mock_result = MagicMock()
        mock_result.returncode = 0
        mock_result.stdout = "Task completed successfully"
        mock_result.stderr = ""

        with patch("subprocess.run", return_value=mock_result):
            result = await run_mano_cua(["run", "test task"], timeout=10)

        assert result["success"] is True
        assert result["stdout"] == "Task completed successfully"
        assert result["returncode"] == 0

    @pytest.mark.asyncio
    async def test_command_not_found(self):
        """Test FileNotFoundError when mano-cua is not installed."""
        with patch(
            "subprocess.run",
            side_effect=FileNotFoundError("mano-cua"),
        ):
            result = await run_mano_cua(["run", "test task"], timeout=10)

        assert result["success"] is False
        assert "not found" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_command_timeout(self):
        """Test timeout handling."""
        with patch(
            "subprocess.run",
            side_effect=subprocess.TimeoutExpired("mano-cua", 10),
        ):
            result = await run_mano_cua(["run", "test task"], timeout=10)

        assert result["success"] is False
        assert "timeout" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_command_failure(self):
        """Test failed command execution (non-zero returncode)."""
        mock_result = MagicMock()
        mock_result.returncode = 1
        mock_result.stdout = ""
        mock_result.stderr = "Error: task failed"

        with patch("subprocess.run", return_value=mock_result):
            result = await run_mano_cua(["run", "test task"], timeout=10)

        assert result["success"] is False
        assert result["returncode"] == 1
        assert result["stderr"] == "Error: task failed"


# ---------------------------------------------------------------------------
# mano_run_task tests
# ---------------------------------------------------------------------------


class TestManoRunTask:
    """Tests for mano_run_task tool."""

    @pytest.mark.asyncio
    async def test_successful_task_execution(self):
        """Test successful task execution with default mode."""
        mock_result = {
            "success": True,
            "stdout": "GUI task executed successfully",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_run_task(task="打开微信")

        assert result.state.value == "success"
        assert "成功" in result.content[0].text
        assert "GUI task executed successfully" in result.content[0].text

    @pytest.mark.asyncio
    async def test_task_with_local_mode(self):
        """Test task execution with local inference mode."""
        mock_result = {
            "success": True,
            "stdout": "Local inference completed",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ) as mock_run:
            result = await mano_run_task(task="打开浏览器", mode="local")

            # Verify --local flag was added
            call_args = mock_run.call_args[0][0]
            assert "--local" in call_args

        assert result.state.value == "success"

    @pytest.mark.asyncio
    async def test_task_with_cloud_mode(self):
        """Test task execution with cloud inference mode."""
        mock_result = {
            "success": True,
            "stdout": "Cloud inference completed",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ) as mock_run:
            result = await mano_run_task(task="搜索内容", mode="cloud")

            # Verify --cloud flag was added
            call_args = mock_run.call_args[0][0]
            assert "--cloud" in call_args

        assert result.state.value == "success"

    @pytest.mark.asyncio
    async def test_task_timeout_custom(self):
        """Test task execution with custom timeout."""
        mock_result = {
            "success": True,
            "stdout": "Task completed",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ) as mock_run:
            result = await mano_run_task(task="测试任务", timeout=600)

            # Verify timeout was passed
            call_kwargs = mock_run.call_args[1]
            assert call_kwargs["timeout"] == 600

        assert result.state.value == "success"

    @pytest.mark.asyncio
    async def test_task_execution_failure(self):
        """Test failed task execution."""
        mock_result = {
            "success": False,
            "error": "Command execution failed",
            "stderr": "Detailed error message",
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_run_task(task="无效任务")

        assert "失败" in result.content[0].text
        assert "Command execution failed" in result.content[0].text

    @pytest.mark.asyncio
    async def test_mano_cua_not_installed(self):
        """Test when mano-cua CLI is not installed."""
        mock_result = {
            "success": False,
            "error": "Command 'mano-cua' not found. Please install: brew tap HanningWang/tap && brew install mano-cua",
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_run_task(task="打开微信")

        assert "失败" in result.content[0].text
        assert "not found" in result.content[0].text.lower()


# ---------------------------------------------------------------------------
# mano_stop_task tests
# ---------------------------------------------------------------------------


class TestManoStopTask:
    """Tests for mano_stop_task tool."""

    @pytest.mark.asyncio
    async def test_successful_stop(self):
        """Test successfully stopping current task."""
        mock_result = {
            "success": True,
            "stdout": "Task stopped",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_stop_task()

        assert "已停止" in result.content[0].text

    @pytest.mark.asyncio
    async def test_stop_failure(self):
        """Test failed stop operation."""
        mock_result = {
            "success": False,
            "error": "No task running",
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_stop_task()

        assert "停止失败" in result.content[0].text


# ---------------------------------------------------------------------------
# mano_status tests
# ---------------------------------------------------------------------------


class TestManoStatus:
    """Tests for mano_status tool."""

    @pytest.mark.asyncio
    async def test_status_ok(self):
        """Test status check when mano-cua is installed."""
        mock_result = {
            "success": True,
            "stdout": "usage: vla.py ...",
            "stderr": "",
            "returncode": 0,
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ) as mock_run:
            result = await mano_status()

            # Verify --help was called
            call_args = mock_run.call_args[0][0]
            assert "--help" in call_args

        assert "状态正常" in result.content[0].text
        assert "命令可用" in result.content[0].text

    @pytest.mark.asyncio
    async def test_status_not_installed(self):
        """Test status check when mano-cua is not installed."""
        mock_result = {
            "success": False,
            "error": "Command 'mano-cua' not found",
        }

        with patch(
            "yanzhiti.agents.tools.mano_p.run_mano_cua",
            return_value=mock_result,
        ):
            result = await mano_status()

        assert "未安装" in result.content[0].text
        assert "brew install" in result.content[0].text.lower()


# ---------------------------------------------------------------------------
# Tool descriptor registration tests
# ---------------------------------------------------------------------------


class TestToolDescriptorRegistration:
    """Tests for tool descriptor registration."""

    def test_mano_run_task_has_descriptor(self):
        """Test that mano_run_task has proper descriptor."""
        from yanzhiti.runtime.tool_registry import ToolDescriptor

        assert hasattr(mano_run_task, "_tool_descriptor")
        desc = mano_run_task._tool_descriptor
        assert isinstance(desc, ToolDescriptor)
        assert desc.name == "mano_run_task"
        assert desc.async_execution is True
        assert "GUI" in desc.description or "自动化" in desc.description

    def test_mano_stop_task_has_descriptor(self):
        """Test that mano_stop_task has proper descriptor."""
        from yanzhiti.runtime.tool_registry import ToolDescriptor

        assert hasattr(mano_stop_task, "_tool_descriptor")
        desc = mano_stop_task._tool_descriptor
        assert isinstance(desc, ToolDescriptor)
        assert desc.name == "mano_stop_task"
        assert desc.async_execution is True

    def test_mano_status_has_descriptor(self):
        """Test that mano_status has proper descriptor."""
        from yanzhiti.runtime.tool_registry import ToolDescriptor

        assert hasattr(mano_status, "_tool_descriptor")
        desc = mano_status._tool_descriptor
        assert isinstance(desc, ToolDescriptor)
        assert desc.name == "mano_status"
        assert desc.async_execution is True