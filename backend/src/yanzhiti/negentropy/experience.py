# -*- coding: utf-8 -*-
"""Mainline D — the experience ledger (action → consequence feedback).

An agent that cannot remember that a tool failed yesterday will call it
the same wrong way tomorrow. This is the "action-perception loop"
applied to tool use: every invocation records what happened, and the
aggregate becomes retrievable advice at planning time.

Two products come out of it:

* :meth:`ExperienceLedger.tool_stats` — per-tool reliability, latency
  and the most recent error, which powers the dashboard and lets
  chronically failing tools be flagged (D2 skill self-evolution).
* :meth:`ExperienceLedger.advice_for` — a short natural-language hint
  injected into planning, e.g. *"web_search failed 4/5 recent calls"*.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import EXPERIENCE_FILE, NegentropyConfig
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger(__name__)

#: Error text longer than this is truncated before storage.
_MAX_ERROR_CHARS = 300

#: A tool needs at least this many recent calls before we are willing to
#: describe it as unreliable — otherwise one bad call condemns it.
_MIN_CALLS_FOR_ADVICE = 3

#: Success rate below which a tool is called out in planning advice.
_UNRELIABLE_THRESHOLD = 0.5


@dataclass
class ToolOutcome:
    """The result of a single tool invocation."""

    tool_name: str
    success: bool
    duration_ms: int = 0
    session_id: str = ""
    agent_id: str = ""
    error: str = ""
    #: Argument *names* only — never values, which may hold secrets.
    arg_keys: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    #: True when this row is a dream-mined counterfactual, not a real outcome.
    counterfactual: bool = False

    def to_record(self) -> dict[str, Any]:
        """Serialise to a ledger row."""
        error = (self.error or "").strip()
        if len(error) > _MAX_ERROR_CHARS:
            error = error[:_MAX_ERROR_CHARS] + "…"
        rec = {
            "ts": utc_now_iso(),
            "tool": self.tool_name,
            "success": bool(self.success),
            "duration_ms": max(0, int(self.duration_ms)),
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "error": error,
            "arg_keys": list(self.arg_keys),
            "metadata": self.metadata,
        }
        if self.counterfactual:
            rec["counterfactual"] = True
        return rec


@dataclass
class ToolStats:
    """Aggregated reliability profile for one tool."""

    tool_name: str
    calls: int = 0
    successes: int = 0
    failures: int = 0
    total_duration_ms: int = 0
    last_error: str = ""
    last_used_at: str = ""

    @property
    def success_rate(self) -> float:
        """Fraction of calls that succeeded, ``1.0`` when never called."""
        return (self.successes / self.calls) if self.calls else 1.0

    @property
    def avg_duration_ms(self) -> int:
        """Mean wall-clock duration across recorded calls."""
        return round(self.total_duration_ms / self.calls) if self.calls else 0

    @property
    def is_unreliable(self) -> bool:
        """Whether the tool fails often enough to warrant a warning."""
        return (
            self.calls >= _MIN_CALLS_FOR_ADVICE
            and self.success_rate < _UNRELIABLE_THRESHOLD
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialise for API responses."""
        return {
            "tool": self.tool_name,
            "calls": self.calls,
            "successes": self.successes,
            "failures": self.failures,
            "success_rate": round(self.success_rate, 4),
            "avg_duration_ms": self.avg_duration_ms,
            "last_error": self.last_error,
            "last_used_at": self.last_used_at,
            "is_unreliable": self.is_unreliable,
        }


class ExperienceLedger:
    """Records tool outcomes and turns them into planning advice."""

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        store: Optional[JsonlStore] = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        if store is not None:
            self._store = store
        else:
            path = self._config.resolved_dir() / EXPERIENCE_FILE
            self._store = JsonlStore(
                path,
                max_entries=self._config.experience_max_entries,
            )

    @property
    def store(self) -> JsonlStore:
        """Underlying ledger store."""
        return self._store

    @property
    def enabled(self) -> bool:
        """Whether tool outcomes are being recorded."""
        return self._config.enabled and self._config.track_experience

    # ── recording ────────────────────────────────────────────────────
    def record(self, outcome: ToolOutcome) -> bool:
        """Append one tool outcome. Never raises."""
        if not self.enabled:
            return False
        return self._store.append(outcome.to_record())

    def record_call(
        self,
        tool_name: str,
        success: bool,
        duration_ms: int = 0,
        session_id: str = "",
        agent_id: str = "",
        error: str = "",
        arg_keys: Optional[list[str]] = None,
        counterfactual: bool = False,
    ) -> bool:
        """Convenience wrapper over :meth:`record`.

        When ``counterfactual`` is True the row is tagged so the dream arena's
        mined negative samples can be distinguished from real outcomes (L3).
        """
        ok = self.record(
            ToolOutcome(
                tool_name=tool_name,
                success=success,
                duration_ms=duration_ms,
                session_id=session_id,
                agent_id=agent_id,
                error=error,
                arg_keys=list(arg_keys or []),
                counterfactual=counterfactual,
            ),
        )
        if ok and success and self._config.gene_feedback and not counterfactual:
            self._maybe_fold_gene(tool_name, error)
        return ok

    def record_near_miss(
        self,
        tool_name: str,
        lesson: str,
        session_id: str = "",
        agent_id: str = "",
    ) -> bool:
        """Record a *near-miss*: a failed-but-informative attempt (D cf).

        A near-miss is not a clean success nor a clean failure — it is the
        counterfactual the free-energy loop learns from: "I almost had it,
        and here is what I would do differently." These feed
        :meth:`counterfactual_advice`, which sharpens planning without
        requiring the mistake to recur.
        """
        if not self._config.enabled or not self._config.experience_record_counterfactual:
            return False
        return self._store.append({
            "ts": utc_now_iso(),
            "tool": tool_name,
            "success": False,
            "near_miss": True,
            "lesson": (lesson or "")[:_MAX_ERROR_CHARS],
            "session_id": session_id,
            "agent_id": agent_id,
        })

    def _maybe_fold_gene(self, tool_name: str, error: str) -> None:
        """Fold a successful tool pattern back into the gene layer (T4)."""
        try:
            from .cross_line_gene import GeneBridge, GeneDelta

            GeneBridge(self._config).record(
                GeneDelta(
                    kind="tool_success",
                    payload={"tool": tool_name, "error_if_any": (error or "")[:120]},
                    confidence=1.0,
                    source="experience.record_call",
                )
            )
        except Exception:  # noqa: BLE001
            logger.exception("negentropy: gene fold on tool success failed")

    # ── querying ─────────────────────────────────────────────────────
    def tool_stats(
        self,
        window: int = 500,
        tool_name: Optional[str] = None,
    ) -> dict[str, ToolStats]:
        """Aggregate the most recent ``window`` rows per tool."""
        stats: dict[str, ToolStats] = {}
        for row in self._store.tail(window):
            name = str(row.get("tool") or "")
            if not name or (tool_name and name != tool_name):
                continue
            entry = stats.setdefault(name, ToolStats(tool_name=name))
            entry.calls += 1
            if row.get("success"):
                entry.successes += 1
            else:
                entry.failures += 1
                error = str(row.get("error") or "")
                if error:
                    entry.last_error = error
            duration = row.get("duration_ms")
            if isinstance(duration, int) and duration > 0:
                entry.total_duration_ms += duration
            timestamp = str(row.get("ts") or "")
            if timestamp:
                entry.last_used_at = timestamp
        return stats

    def unreliable_tools(self, window: int = 500) -> list[ToolStats]:
        """Tools failing more often than they succeed, worst first.

        This is the input to D2: a tool that keeps failing is either
        broken, mis-documented, or being called wrongly — all three are
        actionable.
        """
        candidates = [
            entry
            for entry in self.tool_stats(window).values()
            if entry.is_unreliable
        ]
        return sorted(candidates, key=lambda item: item.success_rate)

    def similar_cases(
        self,
        context: dict[str, Any],
        action: dict[str, Any],
        top_k: int = 3,
        window: int = 500,
    ) -> list[dict[str, Any]]:
        """Return the ``top_k`` most similar historical cases for a dream vote.

        Similarity is a cheap, transparent score: exact tool-name match plus
        overlap of action argument-keys and context keys. This powers Layer-1
        retrieval simulation ("history is prophecy") in :mod:`.dream_arena`.
        Counterfactual rows are excluded — they are dream fabrications, not
        real precedent to imitate.
        """
        if not self.enabled or top_k <= 0:
            return []
        tool = str(action.get("tool") or action.get("name") or "")
        act_keys = set(action.get("arg_keys") or [])
        ctx_keys = set(context.keys())

        scored: list[tuple[float, dict[str, Any]]] = []
        for row in self._store.tail(window):
            if row.get("counterfactual"):
                continue
            row_tool = str(row.get("tool") or "")
            if tool and row_tool and row_tool != tool:
                continue
            score = 0.0
            if row_tool == tool:
                score += 1.0
            r_keys = set(row.get("arg_keys") or [])
            if act_keys and r_keys:
                score += len(act_keys & r_keys) / len(act_keys | r_keys)
            # Context proximity: shared high-stress signals (ctx/budget/error).
            for sig in ("ctx", "budget", "error"):
                if sig in ctx_keys and sig in row:
                    try:
                        if abs(float(context[sig]) - float(row[sig])) < 0.15:
                            score += 0.25
                    except (TypeError, ValueError):
                        pass
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in scored[:top_k]]

    def advice_for(
        self,
        tool_names: list[str],
        window: int = 500,
    ) -> list[str]:
        """Short hints about the given tools, for prompt injection.

        Returns an empty list when there is nothing worth saying, so
        callers can splice it into a prompt unconditionally.
        """
        if not self.enabled or not tool_names:
            return []
        stats = self.tool_stats(window)
        hints: list[str] = []
        for name in tool_names:
            entry = stats.get(name)
            if entry is None or not entry.is_unreliable:
                continue
            hint = (
                f"`{name}` recently failed "
                f"{entry.failures}/{entry.calls} calls"
            )
            if entry.last_error:
                hint += f" (last error: {entry.last_error[:120]})"
            hints.append(hint + ".")
        hints.extend(self.counterfactual_advice(tool_names, window))
        return hints

    def counterfactual_advice(
        self,
        tool_names: list[str],
        window: int = 500,
    ) -> list[str]:
        """Return lessons learned from near-misses (D counterfactual).

        A near-miss is the counterfactual the agent would otherwise have to
        repeat to learn. Surfacing it in planning pre-empts the mistake.
        """
        if not self.enabled or not tool_names:
            return []
        wanted = set(tool_names)
        lessons: list[str] = []
        # Scan recent rows for near-miss lessons of the requested tools.
        for row in self._store.tail(window):
            if not row.get("near_miss"):
                continue
            if str(row.get("tool") or "") not in wanted:
                continue
            lesson = str(row.get("lesson") or "")
            if lesson:
                lessons.append(
                    f"`{row.get('tool')}`: near-miss — {lesson[:160]}."
                )
        return lessons

    def summary(self, window: int = 500) -> dict[str, Any]:
        """Overall tool-use health for the dashboard."""
        stats = self.tool_stats(window)
        calls = sum(entry.calls for entry in stats.values())
        successes = sum(entry.successes for entry in stats.values())
        return {
            "window": window,
            "total_calls": calls,
            "total_successes": successes,
            "total_failures": calls - successes,
            "success_rate": (successes / calls) if calls else 1.0,
            "distinct_tools": len(stats),
            "unreliable": [
                entry.to_dict() for entry in self.unreliable_tools(window)
            ],
            "tools": {
                name: entry.to_dict() for name, entry in sorted(stats.items())
            },
        }
