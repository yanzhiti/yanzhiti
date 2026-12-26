# -*- coding: utf-8 -*-
"""Scroll Context: per-session layered rolling context for long dialogues.

Inspired by QwenPaw v2.1.0 "Scroll Context".  Keeps the most recent turns
verbatim (live window), folds older turns into periodic summaries, and
maintains a lightweight recall index so relevant old turns can be re-injected
into the prompt on demand.  This complements :class:`ReMeLightMemoryManager`
(which persists cross-session knowledge) by managing the in-session context
window so long conversations stop losing detail to a single ``summarize()``.

Design goals
------------
* **Zero-dependency** (stdlib only) so it can be imported anywhere.
* **Backward compatible**: a session with no Scroll Context behaves exactly
  like before (all messages returned verbatim).
* **Cheap recall**: the recall index is a simple inverted keyword index plus
  recency weighting, intentionally not a vector DB.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Tokenize ASCII words as whole tokens, but split CJK into single characters.
# Using ``[\w...]+`` would glue an entire run of Chinese text into one token
# (since \w matches CJK), breaking keyword recall — e.g. "物流单号" would only
# match a query that reproduced the exact surrounding characters.  Splitting
# CJK per-character keeps the recall index small and lets multi-character
# matches win via co-occurrence weighting in :meth:`ScrollContext.build_window`.
_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]")

# Stopwords kept minimal; the index is for recall, not semantic precision.
_STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "else", "of", "to",
    "in", "on", "for", "with", "is", "are", "was", "were", "be", "do", "does",
    "did", "you", "i", "we", "they", "it", "this", "that", "的", "了", "和",
    "是", "在", "我", "你", "他", "她", "它", "这", "那", "有", "个",
}

# A single CJK character is a valid recall token; ASCII tokens need >=2 chars.
# (digits/single letters are too noisy to index on their own)
def _valid_token(tok: str) -> bool:
    if tok in _STOPWORDS:
        return False
    if tok.isascii():
        return len(tok) >= 2
    return True


@dataclass
class _Turn:
    """One conversation turn (a user/assistant exchange)."""

    turn_id: int
    role: str
    text: str
    ts: float
    # Filled when this turn is folded into a summary instead of kept verbatim.
    folded_into: Optional[int] = None


@dataclass
class _Summary:
    turn_id: int
    covers: List[int]  # source turn ids
    text: str
    ts: float


@dataclass
class ScrollContextState:
    live_window: int = 6          # keep last N turns verbatim
    summary_every: int = 12       # fold when accumulated non-live turns hit this
    prune_after: int = 200        # hard cap on stored turns (safety)
    # QwenPaw v2.0.1: history retention (in days).  Turns older than this are
    # folded into a summary and dropped; None/0 disables time-based pruning.
    retain_days: Optional[int] = None
    # Letta 风格 FIFO 严格滑动窗口（§12-3 延伸项）：当 >0 时，live 窗口只允许
    # 同时保留 fifo_window 条「未折叠」turn，更早的即使未被 fold 也强制移出
    # live 视图（但不删数据，仅影响 build_window 的 live 输出）。默认 0=关闭。
    fifo_window: int = 0
    # Letta 风格分页召回（§12-3 延伸项）：recalled 结果按页返回，每页
    # recall_page_size 条，默认 0=与 recall_top_k 一致（不分页）。
    recall_page_size: int = 0
    turns: List[_Turn] = field(default_factory=list)
    summaries: List[_Summary] = field(default_factory=list)
    index: Dict[str, List[int]] = field(default_factory=dict)
    _next_id: int = 0
    _pending_fold: List[int] = field(default_factory=list)

    # ---- persistence -------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        return {
            "live_window": self.live_window,
            "summary_every": self.summary_every,
            "prune_after": self.prune_after,
            "retain_days": self.retain_days,
            "fifo_window": self.fifo_window,
            "recall_page_size": self.recall_page_size,
            "turns": [
                {
                    "turn_id": t.turn_id,
                    "role": t.role,
                    "text": t.text,
                    "ts": t.ts,
                    "folded_into": t.folded_into,
                }
                for t in self.turns
            ],
            "summaries": [
                {
                    "turn_id": s.turn_id,
                    "covers": s.covers,
                    "text": s.text,
                    "ts": s.ts,
                }
                for s in self.summaries
            ],
            "index": self.index,
            "_next_id": self._next_id,
            "_pending_fold": self._pending_fold,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ScrollContextState":
        st = cls(
            live_window=data.get("live_window", 6),
            summary_every=data.get("summary_every", 12),
            prune_after=data.get("prune_after", 200),
            retain_days=data.get("retain_days"),
            fifo_window=data.get("fifo_window", 0),
            recall_page_size=data.get("recall_page_size", 0),
        )
        st.turns = [
            _Turn(
                turn_id=t["turn_id"],
                role=t["role"],
                text=t["text"],
                ts=t.get("ts", 0.0),
                folded_into=t.get("folded_into"),
            )
            for t in data.get("turns", [])
        ]
        st.summaries = [
            _Summary(
                turn_id=s["turn_id"],
                covers=s.get("covers", []),
                text=s["text"],
                ts=s.get("ts", 0.0),
            )
            for s in data.get("summaries", [])
        ]
        st.index = data.get("index", {})
        st._next_id = data.get("_next_id", len(st.turns))
        st._pending_fold = data.get("_pending_fold", [])
        return st


class ScrollContext:
    """Manages the layered rolling context for one session.

    Usage::

        sc = ScrollContext.load(path)          # or ScrollContext() for mem-only
        sc.add_turn("user", "帮我查一下订单 12345")
        sc.add_turn("assistant", "订单 12345 已发货…")
        # Build the prompt window for the next model call:
        window = sc.build_window(query="订单 12345 到哪了")
        # window["live"]   -> list of (role, text) for recent turns
        # window["summary"]-> list of summary texts
        # window["recalled"]-> relevant old turns re-injected by keyword match
        sc.save(path)
    """

    def __init__(
        self,
        state: Optional[ScrollContextState] = None,
        retain_days: Optional[int] = None,
    ):
        self._st = state or ScrollContextState(retain_days=retain_days)

    # ---- construction / IO ------------------------------------------
    @classmethod
    def load(cls, path: str | Path) -> "ScrollContext":
        p = Path(path)
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return cls(ScrollContextState.from_dict(data))
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("ScrollContext.load failed (%s); start fresh", exc)
        return cls()

    def save(self, path: str | Path) -> None:
        p = Path(path)
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(
                json.dumps(self._st.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("ScrollContext.save failed: %s", exc)

    # ---- mutation ----------------------------------------------------
    def add_turn(self, role: str, text: str) -> int:
        """Append a turn and possibly fold older non-live turns."""
        text = (text or "").strip()
        turn = _Turn(
            turn_id=self._st._next_id,
            role=role,
            text=text,
            ts=time.time(),
        )
        self._st.turns.append(turn)
        self._st._next_id += 1
        self._index_turn(turn)
        self._maybe_fold()
        self._maybe_prune()
        return turn.turn_id

    def _index_turn(self, turn: _Turn) -> None:
        for tok in _TOKEN_RE.findall(turn.text.lower()):
            if not _valid_token(tok):
                continue
            self._st.index.setdefault(tok, []).append(turn.turn_id)

    def _maybe_fold(self) -> None:
        """Fold accumulated non-live turns into a summary periodically.

        The most recent ``live_window`` turns stay verbatim.  Everything
        older that is not already folded accrues in ``_pending_fold``; when it
        reaches ``summary_every`` we emit a summary placeholder.  The summary
        text is a compact concatenation (a real LLM summary can be plugged in
        via :meth:`set_summarizer`).
        """
        live = self._st.live_window
        unfoldded = [t for t in self._st.turns if t.folded_into is None]
        if len(unfoldded) <= live:
            return
        # turns older than the live window and not yet folded
        older = unfoldded[:-live]
        for t in older:
            if t.turn_id not in self._st._pending_fold:
                self._st._pending_fold.append(t.turn_id)
        if len(self._st._pending_fold) >= self._st.summary_every:
            self._emit_summary()

    def _emit_summary(self) -> None:
        covered = self._st._pending_fold[:]
        texts = []
        for t in self._st.turns:
            if t.turn_id in covered:
                texts.append(f"[{t.role}] {t.text}")
                t.folded_into = self._st._next_id
        summary_text = self._summarize_texts(texts)
        summary = _Summary(
            turn_id=self._st._next_id,
            covers=covered,
            text=summary_text,
            ts=time.time(),
        )
        self._st.summaries.append(summary)
        self._st._next_id += 1
        self._st._pending_fold = []

    def _summarize_texts(self, texts: List[str]) -> str:
        """Default cheap summarizer.  Override with an LLM via set_summarizer."""
        if self._summarizer:
            try:
                return self._summarizer(texts)
            except Exception as exc:  # pragma: no cover - defensive
                logger.warning("custom summarizer failed, fallback: %s", exc)
        joined = "\n".join(texts)
        if len(joined) <= 400:
            return joined
        return joined[:380] + " …(truncated)"

    _summarizer = None

    def set_summarizer(self, fn) -> None:
        """Plug in an LLM summarizer ``fn(list[str]) -> str``."""
        self._summarizer = fn

    def _maybe_prune(self) -> None:
        # 1) time-based retention (QwenPaw v2.0.1): fold + drop turns older
        #    than ``retain_days``.  Never drop the live window.
        if self._st.retain_days and self._st.retain_days > 0:
            cutoff = time.time() - self._st.retain_days * 86400
            live = self._st.live_window
            live_ids = {
                t.turn_id for t in self._st.turns[-live:]
            } if live > 0 else set()
            stale = [
                t for t in self._st.turns
                if t.ts < cutoff and t.folded_into is None
                and t.turn_id not in live_ids
            ]
            for t in stale:
                if t.turn_id not in self._st._pending_fold:
                    self._st._pending_fold.append(t.turn_id)
            # Fold accumulated stale turns into a summary so the gist survives.
            if len(self._st._pending_fold) >= 1:
                self._emit_summary()
            # Drop old folded turns (their content now lives in summaries).
            kept: List[_Turn] = []
            removed_ids: set = set()
            for t in self._st.turns:
                if t.ts < cutoff and t.folded_into is not None and t.turn_id not in live_ids:
                    removed_ids.add(t.turn_id)
                    continue
                kept.append(t)
            if removed_ids:
                self._st.turns = kept
                for tok in list(self._st.index.keys()):
                    self._st.index[tok] = [
                        tid for tid in self._st.index[tok] if tid not in removed_ids
                    ]
                    if not self._st.index[tok]:
                        del self._st.index[tok]

        # 2) hard cap on stored turns (safety net)
        cap = self._st.prune_after
        if len(self._st.turns) > cap:
            excess = len(self._st.turns) - cap
            removed = self._st.turns[:excess]
            self._st.turns = self._st.turns[excess:]
            removed_ids = {t.turn_id for t in removed}
            # drop index entries pointing only at removed turns
            for tok in list(self._st.index.keys()):
                self._st.index[tok] = [
                    tid for tid in self._st.index[tok] if tid not in removed_ids
                ]
                if not self._st.index[tok]:
                    del self._st.index[tok]

    # ---- retrieval ---------------------------------------------------
    def build_window(
        self,
        query: str = "",
        recall_top_k: int = 4,
        recall_page: int = 0,
    ) -> Dict[str, Any]:
        """Build the layered context window for the next model call.

        Returns a dict with ``live`` (list of ``(role, text)``), ``summary``
        (list of summary strings), and ``recalled`` (re-injected old turns that
        match the query but fell outside the live window).

        Args:
            recall_top_k: 召回候选数（在分页前截取的候选池大小）。
            recall_page:  分页页码（0-based）。当 state.recall_page_size>0
                时生效，仅返回该页的片段；默认 0 返回第一页（兼容旧行为）。
        """
        # Letta 风格 FIFO 严格滑动窗口（§12-3 延伸项）：live 窗口只允许保留
        # fifo_window 条未折叠 turn，更早的强制移出 live 视图（数据不删）。
        if self._st.fifo_window and self._st.fifo_window > 0:
            live = min(self._st.live_window, self._st.fifo_window)
        else:
            live = self._st.live_window
        unfoldded = [t for t in self._st.turns if t.folded_into is None]
        live_turns = unfoldded[-live:] if live > 0 else []
        live_pairs = [(t.role, t.text) for t in live_turns]

        summary_texts = [s.text for s in self._st.summaries]

        # 先算出完整召回候选（未分页），供分页与计数共用
        full_recalled: List[Dict[str, str]] = []
        if query:
            q_tokens = {
                t for t in _TOKEN_RE.findall(query.lower())
                if _valid_token(t)
            }
            if q_tokens:
                scores: Dict[int, int] = {}
                hits: Dict[int, int] = {}  # number of distinct query tokens matched
                live_ids = {t.turn_id for t in live_turns}
                for tok in q_tokens:
                    for tid in self._st.index.get(tok, []):
                        # only recall turns outside the live window
                        if tid in live_ids:
                            continue
                        scores[tid] = scores.get(tid, 0) + 1
                        hits[tid] = hits.get(tid, 0) + 1
                # Reward precise matches (turns hitting several query tokens)
                # so "订单 7" outranks a generic "订单 18" when top_k truncates.
                for tid in list(scores.keys()):
                    if hits.get(tid, 0) >= 2:
                        scores[tid] += hits[tid] * 10
                ranked = sorted(
                    scores.items(),
                    key=lambda kv: (kv[1], self._turn_ts(kv[0])),
                    reverse=True,
                )
                by_id = {t.turn_id: t for t in self._st.turns}
                # Map a folded turn_id -> its summary, so folded (summarised)
                # content can still be recalled via keyword match.
                fold_to_summary = {
                    cid: s
                    for s in self._st.summaries
                    for cid in s.covers
                }
                seen_summary: set = set()
                for tid, _ in ranked[:recall_top_k]:
                    t = by_id.get(tid)
                    if t is None:
                        continue
                    if t.folded_into is None:
                        full_recalled.append({"role": t.role, "text": t.text})
                    else:
                        # Folded turn: recall the summary that covers it.
                        s = fold_to_summary.get(tid)
                        if s is not None and id(s) not in seen_summary:
                            seen_summary.add(id(s))
                            full_recalled.append({"role": "summary", "text": s.text})

        # Letta 风格分页召回（§12-3 延伸项）
        page_size = self._st.recall_page_size
        if page_size and page_size > 0 and full_recalled:
            total_pages = max(1, (len(full_recalled) + page_size - 1) // page_size)
            recall_page = max(0, min(recall_page, total_pages - 1))
            start = recall_page * page_size
            recalled = full_recalled[start:start + page_size]
        else:
            recalled = full_recalled

        return {
            "live": live_pairs,
            "summary": summary_texts,
            "recalled": recalled,
        }

    def _turn_ts(self, turn_id: int) -> float:
        for t in self._st.turns:
            if t.turn_id == turn_id:
                return t.ts
        return 0.0

    # ---- introspection ----------------------------------------------
    def stats(self) -> Dict[str, int]:
        return {
            "turns": len(self._st.turns),
            "summaries": len(self._st.summaries),
            "index_terms": len(self._st.index),
            "pending_fold": len(self._st._pending_fold),
        }
