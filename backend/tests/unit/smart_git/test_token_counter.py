# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_token_counter.py

SPEC-TC-01 / SPEC-TC-02 行为规范测试。
"""
from __future__ import annotations

import pytest

from yanzhiti.smart_git.utils.token_counter import (
    estimate_tokens,
    truncate_to_tokens,
)


# --- SPEC-TC-01: estimate_tokens -------------------------------------------


class TestEstimateTokens:
    def test_empty_string_returns_zero(self) -> None:
        assert estimate_tokens("") == 0

    def test_short_string_at_least_one(self) -> None:
        # 3 chars -> max(1, 3//4=0) = 1
        assert estimate_tokens("abc") == 1

    def test_typical_english_text(self) -> None:
        # 8 chars -> 8//4 = 2
        assert estimate_tokens("abcdefgh") == 2

    def test_long_text(self) -> None:
        text = "x" * 100
        assert estimate_tokens(text) == 25

    def test_chinese_text_counted_by_chars(self) -> None:
        # 4 Chinese chars -> 4//4 = 1
        assert estimate_tokens("你好世界") == 1


# --- SPEC-TC-02: truncate_to_tokens ----------------------------------------


class TestTruncateToTokens:
    def test_zero_max_tokens_returns_original(self) -> None:
        text = "hello world"
        assert truncate_to_tokens(text, 0) == text

    def test_negative_max_tokens_returns_original(self) -> None:
        text = "hello world"
        assert truncate_to_tokens(text, -5) == text

    def test_text_within_limit_returns_unchanged(self) -> None:
        # 8 chars -> 2 tokens; limit 3 -> 12 chars allowed, no truncation
        text = "abcdefgh"
        assert truncate_to_tokens(text, 3) == text

    def test_text_exceeding_limit_is_truncated_with_marker(self) -> None:
        # 20 chars -> 5 tokens; limit 2 -> 8 chars allowed
        text = "x" * 20
        result = truncate_to_tokens(text, 2)
        assert result.endswith("...[truncated]")
        # truncated body should be 8 chars (2*4)
        assert result.startswith("x" * 8)

    def test_truncated_result_length(self) -> None:
        text = "y" * 40
        result = truncate_to_tokens(text, 5)
        # 5 tokens * 4 = 20 chars + marker
        assert result == "y" * 20 + "\n...[truncated]"

    def test_exact_boundary_no_truncation(self) -> None:
        # 8 chars -> 2 tokens; limit 2 -> exactly 8 chars allowed
        text = "abcdefgh"
        assert truncate_to_tokens(text, 2) == text
