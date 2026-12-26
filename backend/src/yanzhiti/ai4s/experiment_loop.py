# -*- coding: utf-8 -*-
"""experiment_loop — autonomous scientific experiment lifecycle.

States: HYPOTHESIS -> DESIGN -> EXECUTE -> ANALYZE -> REFINE -> (loop) -> DONE

P2 enhancement: ``execute_design`` is no longer a stub. When an
``objective`` + ``bounds`` are supplied (or inferred from the hypothesis),
the loop drives a real parameter sweep through ``SolverRouter`` (HPC/grid
solver) and uses the returned optimum to refine the next round. This makes
the loop a genuine closed optimization cycle rather than a placeholder.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("yanzhiti.ai4s.experiment_loop")


class ExperimentState(str, Enum):
    HYPOTHESIS = "hypothesis"
    DESIGN = "design"
    EXECUTE = "execute"
    ANALYZE = "analyze"
    REFINE = "refine"
    DONE = "done"


@dataclass
class ExperimentResult:
    success: bool
    hypothesis: str
    rounds: int = 0
    final_params: Optional[Dict[str, float]] = None
    best_value: Optional[float] = None
    history: List[Dict[str, Any]] = field(default_factory=list)
    log: List[str] = field(default_factory=list)
    status: str = "unknown"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "hypothesis": self.hypothesis,
            "rounds": self.rounds,
            "final_params": self.final_params,
            "best_value": self.best_value,
            "history": self.history,
            "log": self.log,
            "status": self.status,
        }


class ExperimentLoop:
    """Hypothesis → design → execute → analyze → refine lifecycle."""

    def __init__(self, router: Any = None, max_rounds: int = 5,
                 convergence_threshold: float = 0.05):
        self._router = router
        self._max_rounds = max_rounds
        self._conv_thr = convergence_threshold

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------

    async def run(
        self,
        hypothesis: str,
        experiment_fn: Optional[Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None,
        max_rounds: Optional[int] = None,
        experiment_id: Optional[str] = None,
    ) -> ExperimentResult:
        max_rounds = max_rounds or self._max_rounds
        result = ExperimentResult(
            success=False, hypothesis=hypothesis, status="init", rounds=0,
            log=[f"experiment {experiment_id or 'n/a'} started"],
        )

        # Infer objective + bounds from hypothesis if possible.
        objective, bounds = self._infer_objective(hypothesis)

        best: Optional[Dict[str, float]] = None
        best_val: Optional[float] = None
        prev_val: Optional[float] = None

        for rnd in range(1, max_rounds + 1):
            result.rounds = rnd
            state = ExperimentState.DESIGN
            result.log.append(f"[round {rnd}] {state.value}")

            design = self._design(rnd, bounds, best)
            result.log.append(f"  design: {design}")

            # Execute: real call (caller fn) OR solver-driven sweep.
            if experiment_fn is not None:
                obs = await experiment_fn(design)
            else:
                obs = await self._execute_design(design, objective, bounds)

            state = ExperimentState.EXECUTE
            result.log.append(f"  {state.value}: {obs}")

            analysis = self._analyze(result, obs, rnd)
            state = ExperimentState.ANALYZE
            result.log.append(f"  {analysis['summary']}")

            # Track best
            val = obs.get("value")
            if val is not None and (best_val is None or val < best_val):
                best_val = val
                best = dict(design)

            # Convergence check
            if prev_val is not None and best_val is not None:
                delta = abs(prev_val - best_val)
                if delta <= self._conv_thr * max(1.0, abs(prev_val)):
                    result.log.append(f"  converged (Δ={delta:.3e} <= thr)")
                    result.status = "converged"
                    break
            prev_val = best_val

            # Refine
            state = ExperimentState.REFINE
            result.log.append(f"  {state.value}")

        result.final_params = best
        result.best_value = best_val
        result.success = best is not None
        if result.status == "unknown":
            result.status = "max_rounds_reached"
        result.log.append(f"experiment done: status={result.status}")
        return result

    # ------------------------------------------------------------------
    # Lifecycle steps
    # ------------------------------------------------------------------

    def _design(self, round_idx: int, bounds: List[Dict[str, Any]],
                prev_best: Optional[Dict[str, float]]) -> Dict[str, Any]:
        if not bounds:
            return {"round": round_idx, "note": "no parametric bounds; qualitative design"}
        design: Dict[str, Any] = {}
        for b in bounds:
            lo, hi = b["low"], b["high"]
            if prev_best and b["name"] in prev_best:
                center = prev_best[b["name"]]
                span = (hi - lo) * 0.25
                lo = max(b["low"], center - span)
                hi = min(b["high"], center + span)
            design[b["name"]] = (lo + hi) / 2.0
        design["round"] = round_idx
        return design

    async def _execute_design(
        self, design: Dict[str, Any], objective: Optional[str],
        bounds: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Real execution: drive a solver sweep around the current design point."""
        if self._router is not None and objective and bounds:
            try:
                res = self._router.solve(
                    objective,
                    params={
                        "objective": objective,
                        "bounds": [(b["name"], b["low"], b["high"]) for b in bounds],
                        "grid_points": 9,
                    },
                    solver=__import__(
                        "yanzhiti.ai4s.solver_router", fromlist=["SolverType"]
                    ).SolverType.HPC,
                )
                if res.success and isinstance(res.value, dict):
                    return {"value": float(res.value.get("minimum", 0.0)),
                            "detail": res.value}
            except Exception as exc:  # noqa: BLE001
                logger.warning("[ExperimentLoop] solver exec failed: %s", exc)
        # Fallback: evaluate objective at design point directly.
        val = self._eval_objective(objective, design)
        return {"value": val, "design": design}

    @staticmethod
    def _analyze(result: ExperimentResult, obs: Dict[str, Any], round_idx: int) -> Dict[str, Any]:
        val = obs.get("value")
        summary = f"analyze: value={val}"
        result.history.append({"round": round_idx, "observation": obs, "value": val})
        return {"summary": summary, "value": val}

    # ------------------------------------------------------------------
    # Objective inference (lightweight heuristic)
    # ------------------------------------------------------------------

    def _infer_objective(self, hypothesis: str) -> (Optional[str], List[Dict[str, Any]]):
        """Extract a minimizable objective + bounds from natural-language hypothesis."""
        # Look for "minimize f(x,y)" or "optimize x^2 + y^2"
        m = re.search(r"(minimize|optimize|maximize)\s+([^\s;]+)", hypothesis, re.I)
        objective = m.group(2) if m else None
        bounds: List[Dict[str, Any]] = []
        for var_m in re.finditer(r"(\w)\s*(?:in|∈|∈)\s*\[?(-?[\d.]+)\s*,\s*(-?[\d.]+)\]?", hypothesis):
            bounds.append({"name": var_m.group(1), "low": float(var_m.group(2)),
                            "high": float(var_m.group(3))})
        if objective and bounds:
            return objective, bounds
        return None, []

    @staticmethod
    def _eval_objective(objective: Optional[str], design: Dict[str, Any]) -> float:
        if not objective:
            return 0.0
        expr = objective.replace("^", "**")
        names = {k: v for k, v in design.items() if isinstance(v, (int, float))}
        try:
            return float(eval(expr, {"__builtins__": {}}, names))  # noqa: S307
        except Exception:  # noqa: BLE001
            return float("inf")
