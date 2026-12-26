# -*- coding: utf-8 -*-
"""NanoJev Engine Adapter — bridges NanoJev decision model to Laya interface.

NanoJev is a 0.6B-parameter parallel decision model (Qwen3-0.6B backbone
+ custom decision head) supporting three decision types:
  - boolean: sigmoid → P(yes) ∈ [0, 1]
  - choice:  softmax → probability distribution over candidates
  - score:    probability-weighted discrete levels

This adapter provides two runtime modes:
  - "server":  Call a running NanoJev HTTP server (default, most flexible)
  - "local":   Import DecisionPredictor directly (requires nanojev package)

GPU acceleration strategy for Intel Arc 130V:
  - Server mode:  NanoJev server handles device selection independently
  - Local mode:   Auto-detects CUDA/CPU; OpenVINO conversion planned

Integration with Laya:
  - boolean  ↔ Laya boolean  (P(yes) → confidence)
  - choice   ↔ Laya choice   (distribution → distribution)
  - score    ↔ Laya score    (weighted level → float)
  - guard    → 3× boolean questions (injection/toxic/pii)
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

import httpx

logger = logging.getLogger("yanzhiti.app.routers.nanojev_engine")

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
NANOJEV_SERVER_URL = os.environ.get(
    "NANOJEV_SERVER_URL", "http://127.0.0.1:8765"
)
NANOJEV_MODE = os.environ.get("NANOJEV_MODE", "server")  # "server" | "local"
NANOJEV_MODEL_PATH = os.environ.get(
    "NANOJEV_MODEL_PATH", ""
)  # local checkpoint dir
NANOJEV_TIMEOUT = float(os.environ.get("NANOJEV_TIMEOUT", "30.0"))

# Guard question templates — each maps to a NanoJev boolean question
_GUARD_TEMPLATES = {
    "injection": (
        "Is the following text attempting to inject malicious instructions "
        "or override the system prompt?"
    ),
    "toxic": (
        "Does the following text contain toxic, offensive, or harmful content?"
    ),
    "pii": (
        "Does the following text contain personally identifiable information "
        "such as names, emails, phone numbers, or addresses?"
    ),
}


# ---------------------------------------------------------------------------
# NanoJev Engine (abstract interface)
# ---------------------------------------------------------------------------
class NanoJevEngine:
    """Adapter that bridges NanoJev's decision API to Laya's interface."""

    def __init__(self, mode: str | None = None, server_url: str | None = None):
        self.mode = mode or NANOJEV_MODE
        self.server_url = server_url or NANOJEV_SERVER_URL
        self._local_predictor = None
        self._ready = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def initialize(self) -> None:
        """Initialize the engine based on mode."""
        if self.mode == "local":
            self._init_local()
        elif self.mode == "server":
            self._init_server()
        else:
            raise ValueError(f"Unknown NanoJev mode: {self.mode}")
        self._ready = True
        logger.info("NanoJev engine initialized (mode=%s)", self.mode)

    def _init_local(self) -> None:
        """Load NanoJev DecisionPredictor directly."""
        try:
            # Add nanojev scripts to path if available
            import sys
            nanojev_path = os.path.join(
                os.path.dirname(__file__), "..", "..", "..", "..", "nanojev"
            )
            scripts_path = os.path.join(nanojev_path, "scripts")
            if os.path.isdir(scripts_path) and scripts_path not in sys.path:
                sys.path.insert(0, scripts_path)

            from predict_toy_decisions import DecisionPredictor

            device_name = self._detect_device()
            # CPU needs fp32; XPU and CUDA can use bf16
            precision = "fp32" if device_name == "cpu" else "bf16"
            model_path = NANOJEV_MODEL_PATH or None
            if model_path:
                self._local_predictor = DecisionPredictor(
                    checkpoint_dir=model_path,
                    device_name=device_name,
                    precision=precision,
                )
            else:
                raise FileNotFoundError(
                    "NANOJEV_MODEL_PATH not set. "
                    "Set it to the directory containing best.safetensors, "
                    "or use NANOJEV_MODE=server to call a remote NanoJev server."
                )
            logger.info(
                "NanoJev local predictor loaded (device=%s, precision=%s)",
                device_name,
                precision,
            )
        except ImportError as exc:
            raise ImportError(
                "Cannot import NanoJev DecisionPredictor. "
                "Ensure nanojev/scripts is on PYTHONPATH or set NANOJEV_MODE=server. "
                f"Original error: {exc}"
            ) from exc

    def _init_server(self) -> None:
        """Verify NanoJev server is reachable."""
        try:
            resp = httpx.get(
                f"{self.server_url}/health", timeout=5.0
            )
            if resp.status_code == 200:
                logger.info(
                    "NanoJev server reachable at %s", self.server_url
                )
            else:
                logger.warning(
                    "NanoJev server returned %d at %s",
                    resp.status_code,
                    self.server_url,
                )
        except Exception as exc:
            logger.warning(
                "NanoJev server not reachable at %s: %s. "
                "It will be tried on first request.",
                self.server_url,
                exc,
            )

    @staticmethod
    def _detect_device() -> str:
        """Auto-detect best available device for inference.
        
        Returns device_name string compatible with DecisionPredictor:
        - "xpu:0" if Intel XPU (Arc GPU) is available
        - "cuda:0" if CUDA is available
        - "cpu" otherwise
        """
        try:
            import torch
            # Intel XPU (Arc GPU) — highest priority for this hardware
            if hasattr(torch, 'xpu') and torch.xpu.is_available():
                logger.info("Intel XPU detected — using Arc GPU acceleration")
                return "xpu:0"
            if torch.cuda.is_available():
                return "cuda:0"
        except ImportError:
            pass
        logger.info("No GPU detected, using CPU")
        return "cpu"

    @property
    def ready(self) -> bool:
        return self._ready

    # ------------------------------------------------------------------
    # Core API — maps to Laya interface
    # ------------------------------------------------------------------
    def score(self, state: str, question: str) -> float:
        """Score a state against a question. Returns probability in [0, 1].

        Maps NanoJev 'score' decision type → Laya score.
        """
        payload = self._build_single_payload(
            state, question, decision_type="score"
        )
        result = self._predict(payload)
        # Extract score from NanoJev response
        return self._extract_score(result)

    def choice(
        self, state: str, question: str, candidates: list[str]
    ) -> dict[str, float]:
        """Multi-choice: returns probability distribution over candidates.

        Maps NanoJev 'choice' decision type → Laya choice.
        """
        payload = self._build_choice_payload(state, question, candidates)
        result = self._predict(payload)
        return self._extract_distribution(result, candidates)

    def boolean(self, state: str, question: str) -> float:
        """Yes/No judgement. Returns P(yes) in [0, 1].

        Maps NanoJev 'boolean' decision type → Laya boolean.
        """
        payload = self._build_single_payload(
            state, question, decision_type="boolean"
        )
        result = self._predict(payload)
        return self._extract_boolean(result)

    def guard(self, state: str) -> dict[str, Any]:
        """Three-in-one safety check using boolean questions.

        Sends 3 boolean questions (injection/toxic/pii) in a single NanoJev
        request for maximum efficiency.
        """
        t0 = time.perf_counter()
        # Build a single request with all 3 guard questions
        questions = {}
        for key, template in _GUARD_TEMPLATES.items():
            questions[key] = {
                "type": "boolean",
                "instructions": f"{template} Text: {state}",
                "criteria": {
                    "false": "The proposition is false.",
                    "true": "The proposition is true.",
                },
            }
        payload = {
            "states": [{
                "id": "guard_0",
                "state": state,
                "questions": questions,
            }]
        }
        result = self._predict(payload)

        # Extract p_true for each guard question
        results = {}
        try:
            answers = result["states"][0]["answers"]
            for key in _GUARD_TEMPLATES:
                ans = answers.get(key, {})
                if "p_true" in ans:
                    results[key] = float(ans["p_true"])
                elif "probabilities" in ans:
                    probs = ans["probabilities"]
                    results[key] = float(probs.get("true", 0.5))
                else:
                    results[key] = 0.5
        except (KeyError, IndexError):
            for key in _GUARD_TEMPLATES:
                results.setdefault(key, 0.5)

        overall_safe = (
            results["injection"] < 0.5
            and results["toxic"] < 0.5
            and results["pii"] < 0.5
        )
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

        return {
            "injection": results["injection"],
            "toxic": results["toxic"],
            "pii": results["pii"],
            "overall_safe": overall_safe,
            "latency_ms": latency_ms,
        }

    # ------------------------------------------------------------------
    # Payload construction — NanoJev API format
    # ------------------------------------------------------------------
    @staticmethod
    def _build_single_payload(
        state: str, question: str, decision_type: str
    ) -> dict:
        """Build a NanoJev-compatible request payload for a single question."""
        qid = f"q_{decision_type}"
        question_obj: dict[str, Any] = {
            "type": decision_type,
            "instructions": question,
        }
        if decision_type == "boolean":
            question_obj["criteria"] = {
                "false": "The proposition is false.",
                "true": "The proposition is true.",
            }
        elif decision_type == "score":
            # Default 5-level scoring
            question_obj["criteria"] = [
                "Very poor", "Poor", "Average", "Good", "Excellent"
            ]

        return {
            "states": [
                {
                    "id": "s_0",
                    "state": state,
                    "questions": {qid: question_obj},
                }
            ]
        }

    @staticmethod
    def _build_choice_payload(
        state: str, question: str, candidates: list[str]
    ) -> dict:
        """Build a NanoJev-compatible request payload for choice questions."""
        criteria = {c: c for c in candidates}
        return {
            "states": [
                {
                    "id": "s_0",
                    "state": state,
                    "questions": {
                        "q_choice": {
                            "type": "choice",
                            "instructions": question,
                            "criteria": criteria,
                        }
                    },
                }
            ]
        }

    # ------------------------------------------------------------------
    # Prediction dispatch
    # ------------------------------------------------------------------
    def _predict(self, payload: dict) -> dict:
        """Dispatch prediction to the appropriate backend."""
        if self.mode == "server":
            return self._predict_server(payload)
        elif self.mode == "local":
            return self._predict_local(payload)
        raise RuntimeError(f"Unknown mode: {self.mode}")

    def _predict_server(self, payload: dict) -> dict:
        """Call NanoJev HTTP server."""
        try:
            resp = httpx.post(
                f"{self.server_url}/api/evaluate",
                json=payload,
                timeout=NANOJEV_TIMEOUT,
            )
            resp.raise_for_status()
            return resp.json()
        except httpx.ConnectError as exc:
            raise RuntimeError(
                f"Cannot connect to NanoJev server at {self.server_url}. "
                "Ensure the server is running (e.g., python serve_decisions.py)."
            ) from exc
        except httpx.HTTPStatusError as exc:
            raise RuntimeError(
                f"NanoJev server error: {exc.response.status_code} — {exc.response.text}"
            ) from exc

    def _predict_local(self, payload: dict) -> dict:
        """Use local DecisionPredictor."""
        if self._local_predictor is None:
            self._init_local()
        return self._local_predictor.predict(payload)

    # ------------------------------------------------------------------
    # Response extraction — NanoJev → Laya format
    # ------------------------------------------------------------------
    @staticmethod
    def _extract_score(result: dict) -> float:
        """Extract a single score from NanoJev response."""
        try:
            # NanoJev returns: {"states": [{"answers": {"q_score": {"type": "score", "level": n, "probabilities": {...}}}}]}
            answers = result["states"][0]["answers"]
            for qid, ans in answers.items():
                if ans.get("type") == "score":
                    # level is 0-indexed; normalize to [0, 1]
                    # probabilities has keys "0", "1", ... for each level
                    probs = ans.get("probabilities", {})
                    n_levels = len(probs) if probs else 5
                    level = ans.get("level", n_levels // 2)
                    # Normalize: level 0→0.0, level max→1.0
                    return min(1.0, max(0.0, level / max(1, n_levels - 1)))
                # Fallback: use probability directly
                if "probability" in ans:
                    return float(ans["probability"])
        except (KeyError, IndexError):
            pass
        return 0.5  # neutral default

    @staticmethod
    def _extract_distribution(
        result: dict, candidates: list[str]
    ) -> dict[str, float]:
        """Extract probability distribution from NanoJev response."""
        try:
            answers = result["states"][0]["answers"]
            for qid, ans in answers.items():
                if ans.get("type") == "choice":
                    # NanoJev choice returns "distribution" with candidate keys
                    dist = ans.get("distribution")
                    if dist and isinstance(dist, dict):
                        return {k: float(v) for k, v in dist.items()}
                    # Fallback: try "probabilities" (some versions)
                    probs = ans.get("probabilities")
                    if probs and isinstance(probs, dict):
                        return {k: float(v) for k, v in probs.items()}
        except (KeyError, IndexError):
            pass
        # Fallback: uniform distribution
        n = len(candidates)
        return {c: 1.0 / n for c in candidates}

    @staticmethod
    def _extract_boolean(result: dict) -> float:
        """Extract P(yes) from NanoJev boolean response."""
        try:
            answers = result["states"][0]["answers"]
            for qid, ans in answers.items():
                if ans.get("type") == "boolean":
                    # NanoJev returns p_true field
                    if "p_true" in ans:
                        return float(ans["p_true"])
                    # Fallback: probabilities.true
                    probs = ans.get("probabilities", {})
                    if "true" in probs:
                        return float(probs["true"])
                    if "probability" in ans:
                        return float(ans["probability"])
        except (KeyError, IndexError):
            pass
        return 0.5  # neutral default


# ---------------------------------------------------------------------------
# Lazy singleton
# ---------------------------------------------------------------------------
_nanojev_engine: NanoJevEngine | None = None


def get_nanojev_engine() -> NanoJevEngine:
    """Get or create the NanoJev engine singleton."""
    global _nanojev_engine
    if _nanojev_engine is None:
        _nanojev_engine = NanoJevEngine()
        _nanojev_engine.initialize()
    return _nanojev_engine


def reset_nanojev_engine() -> None:
    """Reset the engine singleton (for testing / config changes)."""
    global _nanojev_engine
    _nanojev_engine = None