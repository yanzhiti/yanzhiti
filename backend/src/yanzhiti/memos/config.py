# -*- coding: utf-8 -*-
"""MemOS (memo_local) integration configuration.

Loads connection settings from environment variables via the central
``constant.py`` module so that all YANZHITI_* fallbacks work consistently.
"""
from __future__ import annotations

from ..constant import (
    MEMOS_API_KEY,
    MEMOS_BASE_URL,
    MEMOS_ENABLED,
    MEMOS_MAX_RETRIES,
    MEMOS_TIMEOUT,
)

__all__ = [
    "MEMOS_BASE_URL",
    "MEMOS_API_KEY",
    "MEMOS_TIMEOUT",
    "MEMOS_MAX_RETRIES",
    "MEMOS_ENABLED",
]
