# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_branch_manager.py

SPEC-BM-01 ~ SPEC-BM-03 行为规范测试。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from yanzhiti.smart_git.core.branch_manager import (
    BranchManager,
    ConflictBlock,
    apply_resolution,
    parse_conflicts,
)
from yanzhiti.smart_git.core.git_engine import GitEngine
from yanzhiti.smart_git.core.llm_client import LLMClient
from yanzhiti.smart_git.core.prompt_builder import PromptBuilder
from yanzhiti.smart_git.utils.config import SmartGitConfig


# --- SPEC-BM-01: parse_conflicts ------------------------------------------


class TestParseConflicts:
    def test_no_conflicts_returns_empty(self) -> None:
        text = "line1\nline2\nline3\n"
        assert parse_conflicts(text) == []

    def test_single_conflict_block(self) -> None:
        text = (
            "before\n"
            "<<<<<<< HEAD\n"
            "ours code\n"
            "=======\n"
            "theirs code\n"
            ">>>>>>> feature\n"
            "after\n"
        )
        blocks = parse_conflicts(text)
        assert len(blocks) == 1
        block = blocks[0]
        assert "ours code" in block.ours
        assert "theirs code" in block.theirs
        assert "<<<<<<<" in block.raw
        assert ">>>>>>>" in block.raw
        assert block.start >= 0

    def test_multiple_conflict_blocks(self) -> None:
        text = (
            "<<<<<<< HEAD\n"
            "a1\n"
            "=======\n"
            "b1\n"
            ">>>>>>> x\n"
            "middle\n"
            "<<<<<<< HEAD\n"
            "a2\n"
            "=======\n"
            "b2\n"
            ">>>>>>> y\n"
        )
        blocks = parse_conflicts(text)
        assert len(blocks) == 2
        assert "a1" in blocks[0].ours
        assert "b2" in blocks[1].theirs

    def test_custom_labels_supported(self) -> None:
        text = (
            "<<<<<<< feature/branch\n"
            "feat\n"
            "=======\n"
            "main\n"
            ">>>>>>> refs/heads/main\n"
        )
        blocks = parse_conflicts(text)
        assert len(blocks) == 1
        assert "feat" in blocks[0].ours
        assert "main" in blocks[0].theirs

    def test_block_start_line_is_zero_based(self) -> None:
        text = (
            "line0\n"
            "<<<<<<< HEAD\n"
            "a\n"
            "=======\n"
            "b\n"
            ">>>>>>> x\n"
        )
        blocks = parse_conflicts(text)
        assert blocks[0].start == 1  # second line (0-based)


# --- SPEC-BM-02: apply_resolution -----------------------------------------


class TestApplyResolution:
    def test_replaces_block_with_resolution(self) -> None:
        text = (
            "before\n"
            "<<<<<<< HEAD\n"
            "ours\n"
            "=======\n"
            "theirs\n"
            ">>>>>>> x\n"
            "after\n"
        )
        blocks = parse_conflicts(text)
        result = apply_resolution(text, blocks[0], "merged code")
        assert "merged code" in result
        assert "<<<<<<<" not in result
        assert "=======" not in result
        assert ">>>>>>>" not in result
        assert "before" in result
        assert "after" in result

    def test_empty_resolution_removes_block(self) -> None:
        text = (
            "before\n"
            "<<<<<<< HEAD\n"
            "ours\n"
            "=======\n"
            "theirs\n"
            ">>>>>>> x\n"
            "after\n"
        )
        blocks = parse_conflicts(text)
        result = apply_resolution(text, blocks[0], "")
        assert "<<<<<<<" not in result
        assert "ours" not in result
        assert "theirs" not in result
        assert "before" in result
        assert "after" in result

    def test_other_blocks_untouched(self) -> None:
        text = (
            "<<<<<<< HEAD\n"
            "a1\n"
            "=======\n"
            "b1\n"
            ">>>>>>> x\n"
            "mid\n"
            "<<<<<<< HEAD\n"
            "a2\n"
            "=======\n"
            "b2\n"
            ">>>>>>> y\n"
        )
        blocks = parse_conflicts(text)
        result = apply_resolution(text, blocks[0], "RESOLVED1")
        assert "RESOLVED1" in result
        # Second block should still be present
        assert "<<<<<<<" in result
        assert "a2" in result
        assert "b2" in result


# --- SPEC-BM-03: BranchManager orchestration ------------------------------


@pytest.fixture
def fake_git_engine(tmp_path: Path) -> MagicMock:
    engine = MagicMock(spec=GitEngine)
    engine.cwd = tmp_path
    engine.read_file = AsyncMock()
    return engine


@pytest.fixture
def fake_llm_client() -> MagicMock:
    client = MagicMock(spec=LLMClient)
    client.chat = MagicMock(return_value="AI suggested merge")
    return client


@pytest.fixture
def branch_manager(
    fake_git_engine: MagicMock,
    fake_llm_client: MagicMock,
) -> BranchManager:
    return BranchManager(
        git_engine=fake_git_engine,
        prompt_builder=PromptBuilder(SmartGitConfig()),
        llm_client=fake_llm_client,
    )


class TestBranchManagerResolveFile:
    @pytest.mark.asyncio
    async def test_resolves_single_conflict(
        self,
        branch_manager: BranchManager,
        fake_git_engine: MagicMock,
        fake_llm_client: MagicMock,
    ) -> None:
        conflict_text = (
            "<<<<<<< HEAD\n"
            "ours\n"
            "=======\n"
            "theirs\n"
            ">>>>>>> x\n"
        )
        fake_git_engine.read_file.return_value = conflict_text

        result = await branch_manager.resolve_file("f.py")
        assert result.file_path == "f.py"
        assert len(result.blocks) == 1
        assert len(result.suggestions) == 1
        assert result.suggestions[0] == "AI suggested merge"
        fake_llm_client.chat.assert_called_once()

    @pytest.mark.asyncio
    async def test_no_conflicts_returns_empty_suggestions(
        self,
        branch_manager: BranchManager,
        fake_git_engine: MagicMock,
        fake_llm_client: MagicMock,
    ) -> None:
        fake_git_engine.read_file.return_value = "no conflicts here\n"
        result = await branch_manager.resolve_file("f.py")
        assert result.suggestions == []
        fake_llm_client.chat.assert_not_called()

    @pytest.mark.asyncio
    async def test_multiple_blocks_multiple_suggestions(
        self,
        branch_manager: BranchManager,
        fake_git_engine: MagicMock,
        fake_llm_client: MagicMock,
    ) -> None:
        conflict_text = (
            "<<<<<<< HEAD\na1\n=======\nb1\n>>>>>>> x\n"
            "mid\n"
            "<<<<<<< HEAD\na2\n=======\nb2\n>>>>>>> y\n"
        )
        fake_git_engine.read_file.return_value = conflict_text
        result = await branch_manager.resolve_file("f.py")
        assert len(result.suggestions) == 2
        assert fake_llm_client.chat.call_count == 2


class TestBranchManagerApplyResolutions:
    @pytest.mark.asyncio
    async def test_apply_resolutions_writes_back(
        self,
        branch_manager: BranchManager,
        fake_git_engine: MagicMock,
        tmp_path: Path,
    ) -> None:
        conflict_text = (
            "<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> x\n"
        )
        fake_git_engine.read_file.return_value = conflict_text
        # Make the engine write to a real file so we can verify
        target = tmp_path / "f.py"
        target.write_text(conflict_text, encoding="utf-8")
        # Configure _safe_resolve to return the real path (mock returns
        # a MagicMock by default, which would break file IO).
        fake_git_engine._safe_resolve.return_value = target

        result = await branch_manager.apply_resolutions("f.py", ["merged"])
        assert "merged" in result
        assert "<<<<<<<" not in result
        # File on disk should be updated
        assert "merged" in target.read_text(encoding="utf-8")
