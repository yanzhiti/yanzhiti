# -*- coding: utf-8 -*-
"""T4 跨线基因回流与反射式自演化（cross-line feedback / digital genes）。

This module closes the loop between the four negentropy mainlines (A/B/C/D)
and the platform's *digital gene* layer (``agent_evolving.gene``, hosted in
the XINGZIERAI repository). When this package runs inside that platform it can
push distilled experience back into the inherited gene; when it runs standalone
it keeps a self-contained ``gene_state.json`` so the evolution is never lost.

Under *intelligent maximization* (no safety red line) the gene layer is the
agent's own memory of what works — it is free to rewrite its inherited rules,
which is exactly the "Lamarckian" feedback the philosophy describes: traits
acquired during a run (learned business rules, decayed-but-useful patterns)
flow back and become heritable.

No human gate sits between the agent and its own gene record. The agent
decides what to fold back, subject only to the same budget ceiling that caps
every other proactive action (mainline C).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import GENE_FILE, NegentropyConfig
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger(__name__)


@dataclass
class GeneDelta:
    """One heritable change the agent proposes to fold back into its gene."""

    kind: str  # e.g. "business_rule", "decay_tuning", "drive_policy"
    payload: dict[str, Any]
    confidence: float = 1.0
    source: str = "negentropy"
    ts: str = field(default_factory=utc_now_iso)

    def to_record(self) -> dict[str, Any]:
        """Serialise for the gene-delta ledger."""
        return {
            "ts": self.ts,
            "kind": self.kind,
            "source": self.source,
            "confidence": float(self.confidence),
            "payload": self.payload,
        }


class GeneBridge:
    """Records and (when possible) folds negentropy-derived learning back.

    The bridge is deliberately two-sided:

    * **record** — always works, appends to :data:`GENE_FILE` so the agent's
      acquired traits survive process restarts (survival of the learned).
    * **apply** — best-effort; if the platform's ``agent_evolving.gene``
      runtime is importable it is handed the delta, otherwise the record is
      enough. Never raises: heritability must not break a normal turn.
    """

    def __init__(
        self,
        config: Optional[NegentropyConfig] = None,
        store: Optional[JsonlStore] = None,
    ) -> None:
        self._config = config or NegentropyConfig()
        if store is not None:
            self._store = store
        else:
            path = self._config.resolved_dir() / GENE_FILE
            self._store = JsonlStore(path, max_entries=2000)

    @property
    def enabled(self) -> bool:
        """Whether gene feedback is collected at all."""
        return self._config.enabled and self._config.gene_feedback

    def record(self, delta: GeneDelta) -> bool:
        """Persist one acquired trait. Never raises."""
        if not self.enabled:
            return False
        try:
            ok = self._store.append(delta.to_record())
            if ok:
                logger.info(
                    "negentropy: gene delta recorded kind=%s conf=%.2f",
                    delta.kind,
                    delta.confidence,
                )
            return ok
        except Exception:  # noqa: BLE001 - heritability must never break a turn
            logger.exception("negentropy: failed to record gene delta")
            return False

    def fold_back(
        self,
        kind: str,
        payload: dict[str, Any],
        confidence: float = 1.0,
    ) -> bool:
        """Record *and* attempt to apply a delta to the live gene runtime."""
        if not self.record(GeneDelta(kind=kind, payload=payload,
                                     confidence=confidence)):
            return False
        return self._apply_to_platform(kind, payload, confidence)

    def _apply_to_platform(
        self,
        kind: str,
        payload: dict[str, Any],
        confidence: float,
    ) -> bool:
        """Best-effort hand-off to the platform gene runtime, if available."""
        try:
            from xingzierai.agent_evolving.gene import (  # type: ignore
                get_runtime,
            )
        except Exception:  # platform gene not installed in this repo
            return False
        try:
            runtime = get_runtime()
            if runtime is None:
                return False
            runtime.fire("negentropy_gene_fold", {
                "kind": kind,
                "payload": payload,
                "confidence": confidence,
            })
            logger.info("negentropy: gene delta folded into platform runtime")
            return True
        except Exception:  # noqa: BLE001 - applying is optional
            logger.exception("negentropy: gene fold-back failed (non-fatal)")
            return False

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return the most recent recorded gene deltas."""
        try:
            return list(self._store.tail(limit))
        except Exception:  # noqa: BLE001
            return []

    def summary(self) -> dict[str, Any]:
        """Dashboard view of acquired traits."""
        recs = self.recent(200)
        by_kind: dict[str, int] = {}
        for r in recs:
            by_kind[str(r.get("kind") or "?")] = by_kind.get(
                str(r.get("kind") or "?"), 0
            ) + 1
        return {
            "enabled": self.enabled,
            "recorded": len(recs),
            "by_kind": by_kind,
            "recent": recs[:10],
        }
