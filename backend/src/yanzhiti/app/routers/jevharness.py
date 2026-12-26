# -*- coding: utf-8 -*-
"""JevHarness pipeline execution API — decision pipelines powered by NanoJev.

Endpoints:
  POST /jevharness/guard      — Safety check (injection/toxic/pii)
  POST /jevharness/sentiment  — Sentiment scoring (5 levels)
  POST /jevharness/route      — Input classification (5 categories)
  POST /jevharness/pipeline   — Generic pipeline execution (custom spec)
  GET  /jevharness/specs      — List available pipeline specs
  GET  /jevharness/health     — Health check

Architecture:
  JevHarness PipelineRuntime (v2 parallel) + NanoJevJevClient → NanoJev server (XPU)
"""

from __future__ import annotations

import logging
import os
import sys
import time
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("yanzhiti.app.routers.jevharness")

router = APIRouter(prefix="/jevharness", tags=["jevharness"])

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
JEVHARNESS_NANOJEV_URL = os.environ.get("JEVHARNESS_NANOJEV_URL", "http://127.0.0.1:8765")
JEVHARNESS_MODE = os.environ.get("JEVHARNESS_MODE", "auto")  # "auto" | "mock" | "real"
JEVHARNESS_MAX_WORKERS = int(os.environ.get("JEVHARNESS_MAX_WORKERS", "8"))
JEVHARNESS_BATCH_WINDOW_MS = int(os.environ.get("JEVHARNESS_BATCH_WINDOW_MS", "20"))

# ---------------------------------------------------------------------------
# Lazy imports — auto_jev is in jevharness/ which may not be on sys.path
# ---------------------------------------------------------------------------
_jevharness_path = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "jevharness")
_jevharness_path = os.path.normpath(_jevharness_path)

_client = None
_specs = None
_runtime_cache: dict[str, Any] = {}


def _ensure_path():
    if _jevharness_path not in sys.path:
        sys.path.insert(0, _jevharness_path)


def _get_client():
    global _client
    if _client is not None:
        return _client
    _ensure_path()
    from nanojev_client import NanoJevJevClient, MockNanoJevJevClient
    from batching_client import BatchingJevClient

    if JEVHARNESS_MODE == "mock":
        inner = MockNanoJevJevClient(url=JEVHARNESS_NANOJEV_URL)
    else:
        # auto/real: try real server, fall back to mock
        import httpx
        try:
            r = httpx.get(f"{JEVHARNESS_NANOJEV_URL}/health", timeout=3)
            if r.status_code == 200:
                inner = NanoJevJevClient(url=JEVHARNESS_NANOJEV_URL)
                logger.info("Connected to NanoJev server at %s", JEVHARNESS_NANOJEV_URL)
            else:
                logger.warning("NanoJev server not healthy, using mock client")
                inner = MockNanoJevJevClient(url=JEVHARNESS_NANOJEV_URL)
        except Exception:
            logger.warning("NanoJev server not reachable at %s, using mock client", JEVHARNESS_NANOJEV_URL)
            inner = MockNanoJevJevClient(url=JEVHARNESS_NANOJEV_URL)

    # Wrap with batching client if batch window > 0
    if JEVHARNESS_BATCH_WINDOW_MS > 0:
        _client = BatchingJevClient(inner, batch_window_ms=JEVHARNESS_BATCH_WINDOW_MS)
        logger.info("Batching enabled: window=%dms", JEVHARNESS_BATCH_WINDOW_MS)
    else:
        _client = inner
        logger.info("Batching disabled (batch_window_ms=0)")
    return _client


def _get_specs():
    global _specs
    if _specs is not None:
        return _specs
    _ensure_path()
    from yanzhiti_specs import ALL_SPECS
    _specs = ALL_SPECS
    return _specs


def _get_runtime(spec_name: str):
    if spec_name in _runtime_cache:
        return _runtime_cache[spec_name]
    _ensure_path()
    from auto_jev.spec import validate_spec
    from auto_jev.runtime import PipelineRuntime

    specs = _get_specs()
    if spec_name not in specs:
        raise HTTPException(status_code=404, detail=f"Unknown pipeline spec: {spec_name}")

    spec = validate_spec(specs[spec_name])
    client = _get_client()
    runtime = PipelineRuntime(spec, client, max_workers=JEVHARNESS_MAX_WORKERS)
    _runtime_cache[spec_name] = runtime
    return runtime


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class PipelineRequest(BaseModel):
    """Generic pipeline execution request."""
    spec_name: str = Field(..., description="Pipeline spec name: guard, sentiment, route, multi-step")
    obs: dict = Field(..., description="Observation/state dict")
    memory: dict | None = Field(None, description="Optional memory dict")


class GuardRequest(BaseModel):
    """Guard pipeline request — safety check for user input."""
    text: str = Field(..., description="Text to safety-check")


class SentimentRequest(BaseModel):
    """Sentiment pipeline request."""
    text: str = Field(..., description="Text to analyze sentiment")


class RouteRequest(BaseModel):
    """Route pipeline request — classify user input."""
    text: str = Field(..., description="Text to classify")


class PipelineResponse(BaseModel):
    """Pipeline execution response."""
    spec_name: str
    output: Any
    elapsed_ms: float
    execution: dict | None = None
    trace: list | None = None
    transport: str = "nanojev"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/health")
async def health():
    """Health check — reports NanoJev server status and available specs."""
    client = _get_client()
    specs = _get_specs()
    result = {
        "status": "healthy",
        "mode": JEVHARNESS_MODE,
        "transport": client.transport,
        "nanojev_url": JEVHARNESS_NANOJEV_URL,
        "available_specs": list(specs.keys()),
        "max_workers": JEVHARNESS_MAX_WORKERS,
        "batch_window_ms": JEVHARNESS_BATCH_WINDOW_MS,
    }
    # Add batch stats if batching client
    if hasattr(client, 'get_batch_stats'):
        result["batch_stats"] = client.get_batch_stats()
    return result


@router.get("/specs")
async def list_specs():
    """List available pipeline specs with their descriptions."""
    specs = _get_specs()
    result = {}
    for name, spec in specs.items():
        result[name] = {
            "name": spec["name"],
            "version": spec["version"],
            "jev_model": spec["jev_model"],
            "nodes": [n["id"] for n in spec["nodes"]],
            "node_kinds": {n["id"]: n["kind"] for n in spec["nodes"]},
        }
    return result


@router.post("/guard", response_model=PipelineResponse)
async def run_guard(req: GuardRequest):
    """Run guard pipeline — safety check for injection, toxic content, and PII."""
    start = time.perf_counter()
    runtime = _get_runtime("guard")
    result = runtime.run(obs={"text": req.text})
    elapsed_ms = (time.perf_counter() - start) * 1000
    return PipelineResponse(
        spec_name="guard",
        output=result["output"],
        elapsed_ms=elapsed_ms,
        execution=result.get("execution"),
        trace=result.get("trace"),
        transport=_get_client().transport,
    )


@router.post("/sentiment", response_model=PipelineResponse)
async def run_sentiment(req: SentimentRequest):
    """Run sentiment pipeline — score text sentiment on 5 levels."""
    start = time.perf_counter()
    runtime = _get_runtime("sentiment")
    result = runtime.run(obs={"text": req.text})
    elapsed_ms = (time.perf_counter() - start) * 1000
    return PipelineResponse(
        spec_name="sentiment",
        output=result["output"],
        elapsed_ms=elapsed_ms,
        execution=result.get("execution"),
        trace=result.get("trace"),
        transport=_get_client().transport,
    )


@router.post("/route", response_model=PipelineResponse)
async def run_route(req: RouteRequest):
    """Run route pipeline — classify user input into categories."""
    start = time.perf_counter()
    runtime = _get_runtime("route")
    result = runtime.run(obs={"text": req.text})
    elapsed_ms = (time.perf_counter() - start) * 1000
    return PipelineResponse(
        spec_name="route",
        output=result["output"],
        elapsed_ms=elapsed_ms,
        execution=result.get("execution"),
        trace=result.get("trace"),
        transport=_get_client().transport,
    )


@router.post("/pipeline", response_model=PipelineResponse)
async def run_pipeline(req: PipelineRequest):
    """Run any registered pipeline spec by name."""
    start = time.perf_counter()
    runtime = _get_runtime(req.spec_name)
    result = runtime.run(obs=req.obs, memory=req.memory)
    elapsed_ms = (time.perf_counter() - start) * 1000
    return PipelineResponse(
        spec_name=req.spec_name,
        output=result["output"],
        elapsed_ms=elapsed_ms,
        execution=result.get("execution"),
        trace=result.get("trace"),
        transport=_get_client().transport,
    )