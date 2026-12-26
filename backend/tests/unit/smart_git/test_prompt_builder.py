# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_prompt_builder.py

SPEC-PB-01 ~ SPEC-PB-05 行为规范测试。
"""
from __future__ import annotations

import pytest

from yanzhiti.smart_git.core.prompt_builder import (
    DEFAULT_COMMIT_SYSTEM_PROMPT,
    DEFAULT_CONFLICT_SYSTEM_PROMPT,
    PromptBuilder,
    build_commit_prompt,
    build_conflict_prompt,
)
from yanzhiti.smart_git.utils.config import SmartGitConfig


# --- SPEC-PB-03 / SPEC-PB-04: default system prompts ----------------------


class TestDefaultSystemPrompts:
    def test_commit_system_prompt_non_empty(self) -> None:
        assert isinstance(DEFAULT_COMMIT_SYSTEM_PROMPT, str)
        assert DEFAULT_COMMIT_SYSTEM_PROMPT.strip() != ""

    def test_conflict_system_prompt_non_empty(self) -> None:
        assert isinstance(DEFAULT_CONFLICT_SYSTEM_PROMPT, str)
        assert DEFAULT_CONFLICT_SYSTEM_PROMPT.strip() != ""

    def test_commit_prompt_mentions_conventional_commits(self) -> None:
        lowered = DEFAULT_COMMIT_SYSTEM_PROMPT.lower()
        assert "conventional" in lowered or "commit" in lowered

    def test_conflict_prompt_mentions_review_or_merge(self) -> None:
        lowered = DEFAULT_CONFLICT_SYSTEM_PROMPT.lower()
        assert any(
            kw in lowered for kw in ("review", "merge", "conflict", "code")
        )


# --- SPEC-PB-01: build_commit_prompt --------------------------------------


class TestBuildCommitPrompt:
    def test_includes_diff_content(self) -> None:
        diff = "diff --git a/x b/x\n+added line"
        prompt = build_commit_prompt(diff)
        assert "added line" in prompt

    def test_no_leading_trailing_whitespace_only_lines(self) -> None:
        prompt = build_commit_prompt("some diff")
        # Should be a non-empty string
        assert prompt.strip() == prompt

    def test_empty_diff_still_returns_prompt(self) -> None:
        prompt = build_commit_prompt("")
        assert isinstance(prompt, str)


# --- SPEC-PB-02: build_conflict_prompt ------------------------------------


class TestBuildConflictPrompt:
    def test_includes_file_path(self) -> None:
        prompt = build_conflict_prompt("src/x.py", "<<<<<<< HEAD\na\n")
        assert "src/x.py" in prompt

    def test_includes_conflict_markers(self) -> None:
        conflict = "<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n"
        prompt = build_conflict_prompt("f.py", conflict)
        assert "<<<<<<<" in prompt
        assert "=======" in prompt
        assert ">>>>>>>" in prompt

    def test_includes_conflict_text(self) -> None:
        conflict = "<<<<<<< HEAD\nour code\n=======\ntheir code\n>>>>>>> b\n"
        prompt = build_conflict_prompt("f.py", conflict)
        assert "our code" in prompt
        assert "their code" in prompt


# --- SPEC-PB-05: custom templates -----------------------------------------


class TestCustomTemplates:
    def test_custom_commit_template_used(self) -> None:
        cfg = SmartGitConfig(
            commit_prompt_template="CUSTOM {diff} END"
        )
        builder = PromptBuilder(cfg)
        prompt = builder.build_commit_prompt("DIFFBODY")
        assert prompt == "CUSTOM DIFFBODY END"

    def test_default_template_when_empty(self) -> None:
        cfg = SmartGitConfig()
        builder = PromptBuilder(cfg)
        prompt = builder.build_commit_prompt("DIFFBODY")
        # Should contain the diff body (default template path)
        assert "DIFFBODY" in prompt

    def test_custom_conflict_template_used(self) -> None:
        cfg = SmartGitConfig(
            conflict_prompt_template="RESOLVE {file_path} {conflict_text}"
        )
        builder = PromptBuilder(cfg)
        prompt = builder.build_conflict_prompt("p.py", "CONFLICT")
        assert prompt == "RESOLVE p.py CONFLICT"
