# -*- coding: utf-8 -*-
"""AI4S Channel — Scientific computation API channel for the YanZhiTi platform.

Provides a dedicated REST/WebSocket interface for scientific agent sessions:
- POST /ai4s/compute   — route a computation to the best solver
- POST /ai4s/experiment — trigger an autonomous experiment loop
- GET  /ai4s/tools      — list available scientific tools
- WebSocket /ai4s/ws    — streaming scientific agent session

Configuration:
- AI4S_ENABLED=1        — enable the channel (default: disabled)
- AI4S_PORT=18900       — dedicated port (default: shares main app)
- AI4S_HPC_ENDPOINT     — HPC cluster endpoint URL
- AI4S_QUANTUM_ENDPOINT — quantum backend endpoint URL
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable, Dict, Optional

logger = logging.getLogger("yanzhiti.channels.ai4s")


class AI4SChannel:
    """AI for Science channel — scientific computation & experiment API.

    This channel follows the BaseChannel pattern: start/stop lifecycle,
    message send/receive, and optional WebSocket streaming.

    Default: disabled (AI4S_ENABLED=0). Enable with AI4S_ENABLED=1.
    """

    channel = "ai4s"
    require_human_approval = False  # scientific computation is automated

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self._config = config or {}
        self._enabled = bool(int(self._config.get("enabled", 0)))
        self._running = False
        self._router: Any = None
        self._science_agent: Any = None

    # ------------------------------------------------------------------
    # Lifecycle (BaseChannel-compatible)
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Initialize the AI4S channel."""
        if not self._enabled:
            logger.info("[AI4S] Channel disabled (AI4S_ENABLED=0)")
            return

        try:
            from yanzhiti.ai4s.science_agent import ScienceAgent
            from yanzhiti.ai4s.solver_router import SolverType
        except ImportError as exc:
            logger.warning("[AI4S] Failed to import AI4S modules: %s", exc)
            self._enabled = False
            return

        self._science_agent = ScienceAgent(
            hpc_endpoint=self._config.get("hpc_endpoint"),
            quantum_endpoint=self._config.get("quantum_endpoint"),
            experiment_max_rounds=int(self._config.get("experiment_max_rounds", 5)),
            convergence_threshold=float(self._config.get("convergence_threshold", 0.05)),
        )
        self._router = self._science_agent._router
        self._running = True
        logger.info("[AI4S] Channel started (HPC=%s, Quantum=%s)",
                     "configured" if self._config.get("hpc_endpoint") else "not set",
                     "configured" if self._config.get("quantum_endpoint") else "not set")

    async def stop(self) -> None:
        """Shut down the AI4S channel."""
        self._running = False
        self._science_agent = None
        self._router = None
        logger.info("[AI4S] Channel stopped")

    async def handle_message(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """Process an incoming message.

        Expected message format:
            {"action": "compute|experiment|tools|status", "params": {...}}

        Returns:
            Response dict.
        """
        if not self._running:
            return {"error": "AI4S channel is not running", "status": "unavailable"}

        action = message.get("action", "status")
        params = message.get("params", {})

        if action == "compute":
            return await self._handle_compute(params)
        elif action == "experiment":
            return await self._handle_experiment(params)
        elif action == "tools":
            return await self._handle_tools()
        elif action == "status":
            return self._handle_status()
        else:
            return {"error": f"Unknown action: {action}", "supported": self.get_actions()}

    # ------------------------------------------------------------------
    # Action handlers
    # ------------------------------------------------------------------

    async def _handle_compute(self, params: Dict[str, Any]) -> Dict[str, Any]:
        problem = params.get("problem", "")
        if not problem:
            return {"error": "Missing required field: problem"}

        try:
            from yanzhiti.ai4s.solver_router import SolverType
            solver_str = params.get("solver", "auto")
            solver = SolverType.AUTO
            for st in SolverType:
                if st.value == solver_str:
                    solver = st
                    break

            method = params.get("method", "auto")
            solver_params = params.get("solver_params", {})
            if method != "auto":
                solver_params["method"] = method

            result = self._science_agent.compute(problem, solver_params, solver=solver)
            return result.to_dict()
        except Exception as exc:
            logger.warning("[AI4S] compute failed: %s", exc, exc_info=True)
            return {"error": str(exc), "status": "failed"}

    async def _handle_experiment(self, params: Dict[str, Any]) -> Dict[str, Any]:
        hypothesis = params.get("hypothesis", "")
        if not hypothesis:
            return {"error": "Missing required field: hypothesis"}

        try:
            max_rounds = params.get("max_rounds", None)

            # P2: when no custom experiment_fn is supplied we let the
            # ExperimentLoop drive a REAL solver-backed parameter sweep
            # (ScienceAgent.run_experiment passes its internal SolverRouter).
            # A caller may still provide a `objective`+`bounds` inline.
            result = await self._science_agent.run_experiment(
                hypothesis=hypothesis,
                experiment_fn=None,
                max_rounds=max_rounds,
                experiment_id=params.get("experiment_id"),
            )
            return result.to_dict()
        except Exception as exc:
            logger.warning("[AI4S] experiment failed: %s", exc, exc_info=True)
            return {"error": str(exc), "status": "failed"}

    async def _handle_tools(self) -> Dict[str, Any]:
        return {
            "tools": self._science_agent.get_available_tools(),
            "count": len(self._science_agent.get_available_tools()),
        }

    def _handle_status(self) -> Dict[str, Any]:
        return {
            "channel": "ai4s",
            "enabled": self._enabled,
            "running": self._running,
            "hpc_configured": bool(self._config.get("hpc_endpoint")),
            "quantum_configured": bool(self._config.get("quantum_endpoint")),
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def get_actions() -> list:
        return ["compute", "experiment", "tools", "status"]

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def running(self) -> bool:
        return self._running


# ---------------------------------------------------------------------------
# Channel factory
# ---------------------------------------------------------------------------

def create_ai4s_channel(config: Optional[Dict[str, Any]] = None) -> AI4SChannel:
    """Create an AI4SChannel instance from config dict or environment.

    AI4S is enabled by default. Set ``AI4S_ENABLED=0`` to disable.

    Environment variables:
    - AI4S_ENABLED=0 (default: 1)
    - AI4S_HPC_ENDPOINT
    - AI4S_QUANTUM_ENDPOINT
    - AI4S_EXPERIMENT_MAX_ROUNDS
    - AI4S_CONVERGENCE_THRESHOLD
    """
    import os
    cfg: Dict[str, Any] = dict(config or {})
    cfg.setdefault("enabled", int(os.environ.get("AI4S_ENABLED", 1)))
    if "AI4S_HPC_ENDPOINT" in os.environ:
        cfg["hpc_endpoint"] = os.environ["AI4S_HPC_ENDPOINT"]
    if "AI4S_QUANTUM_ENDPOINT" in os.environ:
        cfg["quantum_endpoint"] = os.environ["AI4S_QUANTUM_ENDPOINT"]
    if "AI4S_EXPERIMENT_MAX_ROUNDS" in os.environ:
        cfg["experiment_max_rounds"] = int(os.environ["AI4S_EXPERIMENT_MAX_ROUNDS"])
    if "AI4S_CONVERGENCE_THRESHOLD" in os.environ:
        cfg["convergence_threshold"] = float(os.environ["AI4S_CONVERGENCE_THRESHOLD"])
    return AI4SChannel(cfg)
