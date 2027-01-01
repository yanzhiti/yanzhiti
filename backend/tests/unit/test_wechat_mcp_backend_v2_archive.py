# -*- coding: utf-8 -*-
"""Regression tests for WeChat MCP V2 archive analyzer.

2027-01-01 bugs in ``yanzhiti/wechat_mcp_backend_v2.py``:

1. ``score_entry`` assigned ``self._compute_clarity(...)`` / ``_compute_relevance(...)``
   without ``await`` — the fields held coroutine objects (never awaited) and
   ``quality_weighted`` stayed at its pre-scoring value.
2. ``update_entry_state`` did ``self._pending_counter[entry_id] += 1`` (KeyError on
   any new id) and then ``return entry`` where ``entry`` was undefined (NameError).
"""

from __future__ import annotations

import asyncio

import pytest

from yanzhiti.wechat_mcp_backend_v2 import (
    ArchiveAnalyzer,
    ArchiveEntry,
    ArchiveState,
)


def test_score_entry_awaits_scorers_and_recomputes_weighted():
    analyzer = ArchiveAnalyzer()
    entry = ArchiveEntry(id="e1", source="observation hypothesis")

    scored = asyncio.run(analyzer.score_entry(entry))

    assert scored.clarity_score == pytest.approx(0.95)
    assert scored.relevance_score == pytest.approx(0.9)
    assert scored.quality_weighted == pytest.approx((0.95 + 0.9) / 2)


def test_update_entry_state_handles_first_seen_id_and_returns_entry():
    analyzer = ArchiveAnalyzer()

    first = asyncio.run(analyzer.update_entry_state("e1"))
    second = asyncio.run(analyzer.update_entry_state("e1"))

    assert isinstance(first, ArchiveEntry) and first.id == "e1"
    assert first.source == ArchiveState.ACTIVE.value
    assert second.source == ArchiveState.PENDING.value
    assert second.last_used_round == 2
