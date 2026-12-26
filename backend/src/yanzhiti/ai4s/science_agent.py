# -*- coding: utf-8 -*-
"""science_agent — lightweight orchestration for science-specialized agents.

Wires together:
- SolverRouter  (numerical / symbolic / analytic / hpc / quantum)
- scientific_tools (compute, analyze, DOE, literature)
- ExperimentLoop (closed-loop autonomous experiments, P2 real execution)
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from yanzhiti.ai4s.solver_router import SolverRouter, SolverType
from yanzhiti.ai4s.experiment_loop import ExperimentLoop
from yanzhiti.ai4s.scientific_tools import (
    compute_formula,
    solve_symbolic,
    analyze_data,
    plan_experiment,
    literature_search,
)

logger = logging.getLogger("yanzhiti.ai4s.science_agent")


class ScienceAgent:
    """Orchestrates scientific computation, analysis, literature and experiments."""

    def __init__(
        self,
        hpc_endpoint: Optional[str] = None,
        quantum_endpoint: Optional[str] = None,
        experiment_max_rounds: int = 5,
        convergence_threshold: float = 0.05,
        solver_fallback: bool = True,
    ):
        self._hpc_endpoint = hpc_endpoint
        self._quantum_endpoint = quantum_endpoint
        self._router = SolverRouter(enable_fallback=solver_fallback)
        self._loop = ExperimentLoop(
            router=self._router,
            max_rounds=experiment_max_rounds,
            convergence_threshold=convergence_threshold,
        )

    # ------------------------------------------------------------------
    # compute
    # ------------------------------------------------------------------

    def compute(self, problem: str, params: Optional[Dict[str, Any]] = None,
                solver: SolverType = SolverType.AUTO) -> Any:
        return self._router.solve(
            problem,
            params or {},
            solver=solver,
            hpc_endpoint=self._hpc_endpoint,
            quantum_endpoint=self._quantum_endpoint,
        )

    # ------------------------------------------------------------------
    # analysis / DOE / literature
    # ------------------------------------------------------------------

    def analyze(self, data: List[float], x: Optional[List[float]] = None,
                fit_degree: int = 1) -> Dict[str, Any]:
        return analyze_data(data, x, fit_degree)

    def plan_doe(self, factors: List[Dict[str, Any]], levels: Optional[int] = None,
                 design: str = "full") -> Dict[str, Any]:
        return plan_experiment(factors, levels, design)

    def search_literature(self, query: str, max_results: int = 5,
                          use_arxiv: bool = True) -> Dict[str, Any]:
        return literature_search(query, max_results, use_arxiv)

    # ------------------------------------------------------------------
    # experiment loop
    # ------------------------------------------------------------------

    async def run_experiment(
        self,
        hypothesis: str,
        experiment_fn: Optional[Any] = None,
        max_rounds: Optional[int] = None,
        experiment_id: Optional[str] = None,
    ) -> Any:
        return await self._loop.run(
            hypothesis=hypothesis,
            experiment_fn=experiment_fn,
            max_rounds=max_rounds,
            experiment_id=experiment_id,
        )

    # ------------------------------------------------------------------
    # meta
    # ------------------------------------------------------------------

    def get_available_tools(self) -> List[str]:
        return [
            "compute_formula",
            "solve_symbolic",
            "analyze_data",
            "plan_experiment",
            "literature_search",
            "run_experiment",
        ]

    def supports_quantum(self) -> bool:
        return self._quantum_endpoint is not None

    def supports_hpc(self) -> bool:
        return self._hpc_endpoint is not None
