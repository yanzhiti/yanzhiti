# -*- coding: utf-8 -*-
"""Tests for agents.context.scroll_context (QwenPaw-style Scroll Context)."""
import json
import tempfile
from pathlib import Path

import pytest

from yanzhiti.agents.context.scroll_context import ScrollContext


def test_live_window_kept_verbatim():
    sc = ScrollContext()
    sc._st.live_window = 4
    for i in range(10):
        sc.add_turn("user", f"message {i}")
        sc.add_turn("assistant", f"reply {i}")
    win = sc.build_window()
    # 20 turns total, live_window=4 -> last 4 verbatim
    assert len(win["live"]) == 4
    assert win["live"][-1] == ("assistant", "reply 9")


def test_fold_emits_summary_when_threshold_reached():
    sc = ScrollContext()
    sc._st.live_window = 2
    sc._st.summary_every = 4
    for i in range(12):  # 12 turns -> 10 older than live -> 1 fold at 4, 1 at 8
        sc.add_turn("user", f"topic alpha {i}")
    stats = sc.stats()
    # at least one summary produced from non-live turns
    assert stats["summaries"] >= 1
    assert len(win_summaries := sc.build_window()["summary"]) >= 1


def test_recall_reinjects_relevant_old_turn():
    sc = ScrollContext()
    sc._st.live_window = 2
    sc._st.summary_every = 100  # disable folding so older turns stay indexable
    for i in range(20):
        if i == 7:
            sc.add_turn("user", "订单 7 的物流单号是多少")
        else:
            sc.add_turn("user", f"订单 {i} 已发货")
    sc.add_turn("assistant", "订单 7 物流单号 SF123456")
    # query about order 7; turn 7 is far outside the live window (last 2)
    win = sc.build_window(query="订单 7 物流单号", recall_top_k=3)
    recalled_text = " ".join(r["text"] for r in win["recalled"])
    assert "订单 7" in recalled_text


def test_persistence_roundtrip(tmp_path: Path):
    p = tmp_path / "scroll.json"
    sc = ScrollContext()
    sc._st.live_window = 3
    for i in range(15):
        sc.add_turn("user", f"x{i} keyword-zzz")
    sc.save(p)
    assert p.exists()
    reloaded = ScrollContext.load(p)
    assert reloaded.stats()["turns"] == 15
    # recall survives reload
    win = reloaded.build_window(query="keyword-zzz")
    assert any("keyword-zzz" in r["text"] for r in win["recalled"])


def test_prune_respects_cap():
    sc = ScrollContext()
    sc._st.live_window = 2
    sc._st.summary_every = 1000  # never fold
    sc._st.prune_after = 50
    for i in range(200):
        sc.add_turn("user", f"msg {i}")
    assert len(sc._st.turns) == 50


def test_retain_days_folds_and_drops_old_turns():
    sc = ScrollContext(retain_days=1)
    sc._st.live_window = 2
    sc._st.summary_every = 1000  # disable count-based folding
    sc.set_summarizer(lambda texts: "OLD:" + "|".join(texts))
    # old turn (2 days ago) + recent turns
    sc.add_turn("user", "old secret topic 1")
    old_id = sc._st.turns[-1].turn_id
    sc._st.turns[-1].ts -= 2 * 86400
    for i in range(3):
        sc.add_turn("user", f"recent topic {i}")
    # _maybe_prune is called inside add_turn -> old turn folded + dropped
    assert all(t.turn_id != old_id for t in sc._st.turns)
    # its gist survives as a summary
    summaries = sc.build_window()["summary"]
    assert any("OLD:" in s for s in summaries)


def test_retain_days_disabled_by_default():
    sc = ScrollContext()
    assert sc._st.retain_days is None


def test_retain_days_persists_roundtrip(tmp_path: Path):
    p = tmp_path / "scroll_retain.json"
    sc = ScrollContext(retain_days=7)
    sc.add_turn("user", "hello")
    sc.save(p)
    reloaded = ScrollContext.load(p)
    assert reloaded._st.retain_days == 7


def test_custom_summarizer_used():
    sc = ScrollContext()
    sc._st.live_window = 1
    sc._st.summary_every = 2
    called = {}

    def fake_sum(texts):
        called["n"] = len(texts)
        return "SUMMARY:" + "|".join(texts)

    sc.set_summarizer(fake_sum)
    for i in range(6):
        sc.add_turn("user", f"t{i}")
    assert called.get("n", 0) >= 2
    assert any("SUMMARY:" in s for s in sc.build_window()["summary"])
