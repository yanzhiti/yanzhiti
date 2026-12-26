# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_git_engine.py

SPEC-GE-01 ~ SPEC-GE-05 行为规范测试。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from yanzhiti.smart_git.core.git_engine import GitEngine
from yanzhiti.utils.command_runner import CommandResult


def _make_result(rc: int = 0, out: str = "", err: str = "") -> CommandResult:
    return CommandResult(
        command=["git"],
        returncode=rc,
        stdout=out,
        stderr=err,
    )


@pytest.fixture
def mock_runner(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Patch run_command_async used by GitEngine to a controllable mock."""
    from yanzhiti.smart_git.core import git_engine as ge_module

    mock = MagicMock()
    mock.run_command_async = AsyncMock()
    # GitEngine imports run_command_async at module level; patch the symbol.
    monkeypatch.setattr(ge_module, "run_command_async", mock.run_command_async)
    return mock


# --- SPEC-GE-01: init ------------------------------------------------------


class TestGitEngineInit:
    def test_init_stores_cwd_without_running_git(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        engine = GitEngine(tmp_path)
        assert engine.cwd == tmp_path
        # No git command should have been invoked during construction.
        mock_runner.run_command_async.assert_not_called()


# --- SPEC-GE-02: get_staged_diff ------------------------------------------


class TestGetStagedDiff:
    @pytest.mark.asyncio
    async def test_returns_stdout_when_present(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(
            out="diff --git a/x b/x\n+added"
        )
        engine = GitEngine(tmp_path)
        result = await engine.get_staged_diff()
        assert "diff --git" in result
        assert "+added" in result

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_changes(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="")
        engine = GitEngine(tmp_path)
        assert await engine.get_staged_diff() == ""

    @pytest.mark.asyncio
    async def test_binary_files_lines_filtered(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        out = (
            "diff --git a/bin b/bin\n"
            "Binary files a/bin and b/bin differ\n"
            "diff --git a/x b/x\n+text\n"
        )
        mock_runner.run_command_async.return_value = _make_result(out=out)
        engine = GitEngine(tmp_path)
        result = await engine.get_staged_diff()
        assert "Binary files" not in result
        assert "+text" in result


# --- SPEC-GE-03: safe_diff ------------------------------------------------


class TestSafeDiff:
    @pytest.mark.asyncio
    async def test_full_diff_no_path(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="patch")
        engine = GitEngine(tmp_path)
        result = await engine.safe_diff()
        assert result == "patch"
        args = mock_runner.run_command_async.call_args
        # Should call git diff (no --staged by default)
        cmd = args.args[0]
        assert cmd[:2] == ["git", "diff"]

    @pytest.mark.asyncio
    async def test_staged_flag_adds_staged(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="s")
        engine = GitEngine(tmp_path)
        await engine.safe_diff(staged=True)
        cmd = mock_runner.run_command_async.call_args.args[0]
        assert "--staged" in cmd

    @pytest.mark.asyncio
    async def test_single_path_diff(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="p")
        engine = GitEngine(tmp_path)
        await engine.safe_diff(path="src/x.py")
        cmd = mock_runner.run_command_async.call_args.args[0]
        assert "--" in cmd
        assert "src/x.py" in cmd

    @pytest.mark.asyncio
    async def test_truncates_when_exceeding_max_chars(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        long_out = "x" * 500
        mock_runner.run_command_async.return_value = _make_result(out=long_out)
        engine = GitEngine(tmp_path)
        result = await engine.safe_diff(max_chars=100)
        assert result.endswith("...[truncated]")
        assert len(result) < len(long_out)

    @pytest.mark.asyncio
    async def test_no_truncation_when_under_limit(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="short")
        engine = GitEngine(tmp_path)
        result = await engine.safe_diff(max_chars=1000)
        assert result == "short"

    @pytest.mark.asyncio
    async def test_binary_filtered_in_safe_diff(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        # Use realistic git output format: "Binary files a/x and b/x differ"
        out = "Binary files a/bin and b/bin differ\n+text\n"
        mock_runner.run_command_async.return_value = _make_result(out=out)
        engine = GitEngine(tmp_path)
        result = await engine.safe_diff()
        assert "Binary files" not in result
        assert "+text" in result


# --- SPEC-GE-04: list_conflicted_files ------------------------------------


class TestListConflictedFiles:
    @pytest.mark.asyncio
    async def test_returns_files_when_conflicts(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(
            out="src/a.py\nsrc/b.py\n"
        )
        engine = GitEngine(tmp_path)
        files = await engine.list_conflicted_files()
        assert files == ["src/a.py", "src/b.py"]

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_conflicts(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(out="")
        engine = GitEngine(tmp_path)
        assert await engine.list_conflicted_files() == []

    @pytest.mark.asyncio
    async def test_deduplicates_preserving_order(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        mock_runner.run_command_async.return_value = _make_result(
            out="src/a.py\nsrc/a.py\nsrc/b.py\n"
        )
        engine = GitEngine(tmp_path)
        files = await engine.list_conflicted_files()
        assert files == ["src/a.py", "src/b.py"]


# --- SPEC-GE-05: read_file ------------------------------------------------


class TestReadFile:
    @pytest.mark.asyncio
    async def test_reads_utf8_content(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        (tmp_path / "x.py").write_text("print('你好')", encoding="utf-8")
        engine = GitEngine(tmp_path)
        content = await engine.read_file("x.py")
        assert "你好" in content

    @pytest.mark.asyncio
    async def test_rejects_path_escape(
        self, tmp_path: Path, mock_runner: MagicMock
    ) -> None:
        engine = GitEngine(tmp_path)
        with pytest.raises(Exception):
            await engine.read_file("../../etc/passwd")
