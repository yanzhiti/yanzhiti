# -*- coding: utf-8 -*-
"""Token 估算与截断策略。

实现 SPEC-TC-01 / SPEC-TC-02。
"""
from __future__ import annotations

_TRUNCATED_MARKER = "\n...[truncated]"


def estimate_tokens(text: str) -> int:
    """估算文本的 token 数（近似 1 token ≈ 4 字符）。"""
    if not text:
        return 0
    return max(1, len(text) // 4)


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """按 token 上限截断文本，超限时追加截断标记。"""
    if max_tokens <= 0:
        return text
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + _TRUNCATED_MARKER
