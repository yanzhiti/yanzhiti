# -*- coding: utf-8 -*-
"""GeneRuntime: the executable gene engine embedded in every child app.

This is the *de-atomized* kernel — a lightweight, dependency-free runtime that:
  * enforces the inherited constitution (``enforce_constitution``),
  * fires business rules on tool success/error (``fire``),
  * tracks relation gravity traversals,
  * periodically optimises + saves, and folds a Lamarckian delta on exit.

The delivered ``load_gene.py`` imports only this module so child apps do NOT
need to install the full ``yanzhiti`` package.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from .schema import BusinessDNA, BusinessRule, GeneManifest


logger = logging.getLogger(__name__)


class GeneRuntime:
    """Stateful, thread-safe gene runtime for a single child application."""

    def __init__(
        self,
        gene: BusinessDNA,
        enforce_constitution: bool = True,
        state_path: str | None = None,
    ) -> None:
        self.gene = gene
        self.enforce_constitution = enforce_constitution
        self._state_path = state_path or os.environ.get("GENE_STATE_PATH")
        self._lock = threading.RLock()
        # relation traversals: relation_id -> count
        self._traversals: dict[str, int] = {}
        self._last_optimize = time.time()
        self._loaded_state()

    # ---- lifecycle --------------------------------------------------------
    def _loaded_state(self) -> None:
        if not self._state_path or not Path(self._state_path).exists():
            return
        try:
            data = json.loads(Path(self._state_path).read_text(encoding="utf-8"))
            for r in data.get("rules", []):
                rule = self._find_rule(r.get("id"))
                if rule:
                    rule.uses = r.get("uses", rule.uses)
                    rule.success = r.get("success", rule.success)
                    rule.priority = r.get("priority", rule.priority)
            self._traversals = data.get("traversals", {})
            logger.info("GeneRuntime: loaded evolution state")
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("GeneRuntime: failed loading state: %s", exc)

    # ---- rule lookup ------------------------------------------------------
    def _find_rule(self, rule_id: str) -> BusinessRule | None:
        for r in self.gene.rules:
            if r.id == rule_id:
                return r
        return None

    # ---- firing (the executable business law) -----------------------------
    def fire(self, event: str, tool: str, ok: bool) -> dict[str, Any]:
        """Fire all rules matching ``event`` for ``tool``.

        ``event`` is one of ``on_success`` / ``on_error``. Each rule whose
        ``when`` matches the event increments its ``uses``; successful actions
        increment ``success``. Returns a small telemetry dict. Exceptions are
        swallowed so the host application is never broken by the gene layer.
        """
        fired: list[str] = []
        with self._lock:
            for rule in self.gene.rules:
                if rule.when != event:
                    continue
                if rule.unless and rule.unless == tool:
                    continue
                rule.uses += 1
                if ok:
                    rule.success += 1
                fired.append(rule.id)
        if fired:
            logger.debug(
                "GeneRuntime.fire %s tool=%s rules=%s", event, tool, fired
            )
        return {"event": event, "tool": tool, "fired": fired}

    def traverse(self, relation_id: str) -> None:
        """Record a relation gravity traversal (used by recompute_gravity)."""
        with self._lock:
            self._traversals[relation_id] = self._traversals.get(relation_id, 0) + 1

    def recompute_gravity(self) -> dict[str, float]:
        """Recompute effective relation weights from traversal frequency."""
        out: dict[str, float] = {}
        with self._lock:
            for rel in self.gene.relations:
                freq = self._traversals.get(rel.id, 0)
                out[rel.id] = rel.weight * (1.0 + 0.1 * freq)
        return out

    # ---- optimization / persistence --------------------------------------
    def optimize(self) -> None:
        """Decay rarely-used rules' priority; promote battle-tested ones."""
        with self._lock:
            for rule in self.gene.rules:
                if rule.uses == 0:
                    rule.priority = max(0.1, rule.priority * 0.99)
                elif rule.success_rate >= 0.8:
                    rule.priority = min(5.0, rule.priority + 0.05)

    def report(self) -> dict[str, Any]:
        """Produce the Lamarckian evolution delta for the platform to ingest."""
        with self._lock:
            return {
                "domain": self.gene.domain,
                "rules": [
                    {
                        "id": r.id,
                        "uses": r.uses,
                        "success": r.success,
                        "priority": round(r.priority, 4),
                    }
                    for r in self.gene.rules
                ],
                "traversals": dict(self._traversals),
                "generated_at": time.time(),
            }

    def save(self, path: str | None = None) -> str:
        target = path or self._state_path
        if not target:
            return ""
        with self._lock:
            payload = {
                "rules": [
                    {
                        "id": r.id,
                        "uses": r.uses,
                        "success": r.success,
                        "priority": r.priority,
                    }
                    for r in self.gene.rules
                ],
                "traversals": self._traversals,
            }
            Path(target).write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return target

    def _auto_optimize_if_due(self) -> None:
        now = time.time()
        if now - self._last_optimize > 60:
            self.optimize()
            self._last_optimize = now

    def register_atexit(self) -> None:
        """Register an atexit hook that writes the evolution delta."""
        atexit.register(self._atexit_write)

    def _atexit_write(self) -> None:
        try:
            delta = self.report()
            if self._state_path:
                self.save(self._state_path)
            env_out = os.environ.get("GENE_DELTA_PATH")
            if env_out:
                Path(env_out).write_text(
                    json.dumps(delta, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                logger.info("GeneRuntime: wrote evolved delta -> %s", env_out)
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("GeneRuntime atexit write failed: %s", exc)

    # ---- constitution enforcement -----------------------------------------
    def check_constitution(self, proposed_action: str) -> tuple[bool, str]:
        """Return (allowed, reason). When enforce_constitution is False,
        always allows. Used by child apps as a guard before risky operations."""
        if not self.enforce_constitution:
            return True, ""
        for rule in self.gene.rules:
            if rule.when == "constitution" and rule.do == proposed_action:
                return False, f"blocked by rule {rule.id}: {rule.name}"
        return True, ""


def get_runtime() -> GeneRuntime | None:
    """Process-wide singleton accessor used by host apps."""
    return _RUNTIME


_RUNTIME: GeneRuntime | None = None


def init_runtime(
    gene: BusinessDNA | None = None,
    manifest: GeneManifest | None = None,
    enforce_constitution: bool = True,
    state_path: str | None = None,
) -> GeneRuntime:
    """Initialise the process-wide gene runtime (idempotent).

    Either ``gene`` or ``manifest`` must be supplied by the host; in the
    delivered package, ``load_gene.init_runtime`` calls this with a parsed
    manifest.
    """
    global _RUNTIME
    if _RUNTIME is not None:
        return _RUNTIME
    if manifest is not None:
        gene = manifest.gene
    if gene is None:
        raise ValueError("init_runtime requires gene or manifest")
    rt = GeneRuntime(
        gene=gene,
        enforce_constitution=enforce_constitution,
        state_path=state_path,
    )
    rt.register_atexit()
    _RUNTIME = rt
    return rt
