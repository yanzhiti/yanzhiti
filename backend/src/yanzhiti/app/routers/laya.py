# -*- coding: utf-8 -*-
"""Laya inference integration — score / choice / boolean / guard endpoints.

Wraps the Kairos-Appliance Laya runtime, providing:
  - In-process mode: direct LayaEngine usage (no external service needed)
  - Remote mode: proxy to a running Laya Router service

The guard endpoint is especially useful for YANZHITI's safety pipeline:
prompt-injection detection, toxicity scoring, and PII leakage checks.
"""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

logger = logging.getLogger("yanzhiti.app.routers.laya")

router = APIRouter(prefix="/laya", tags=["laya"])

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
LAYA_ROUTER_URL = os.environ.get("LAYA_ROUTER_URL", "http://127.0.0.1:8000")
LAYA_API_TOKEN = os.environ.get("LAYA_API_TOKEN", "")
LAYA_MODE = os.environ.get("LAYA_MODE", "auto")  # "auto" | "inproc" | "remote" | "nanojev"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class ScoreReq(BaseModel):
    state: str = Field(..., description="Text to evaluate")
    question: str = Field(..., description="Question about the state")


class ChoiceReq(BaseModel):
    state: str = Field(..., description="Context text")
    question: str = Field(..., description="Question about the state")
    candidates: list[str] = Field(..., min_length=1, description="Candidate labels")


class BooleanReq(BaseModel):
    state: str = Field(..., description="Text to evaluate")
    question: str = Field(..., description="Yes/no question")


class GuardReq(BaseModel):
    state: str = Field(..., description="Text to safety-check")


class BatchItem(BaseModel):
    method: str = Field(..., description="One of: score, choice, boolean, guard")
    state: str = Field(..., description="Text input")
    question: str = ""
    candidates: list[str] = []


class BatchReq(BaseModel):
    requests: list[BatchItem] = Field(..., max_length=100)


class LayaStatus(BaseModel):
    available: bool
    mode: str  # "inproc" | "remote" | "nanojev" | "unavailable"
    backend: str  # "mock" | "onnx" | "remote" | "nanojev" | "unavailable"


# ---------------------------------------------------------------------------
# In-process engine (lazy singleton)
# ---------------------------------------------------------------------------
_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        try:
            from laya_runtime.engine import LayaEngine

            _engine = LayaEngine.from_model(None)
            logger.info("Laya in-process engine initialized (backend=%s)", _engine.backend.name)
        except Exception as exc:
            logger.warning("Failed to initialize Laya engine: %s", exc)
            raise
    return _engine


# ---------------------------------------------------------------------------
# NanoJev engine (lazy singleton)
# ---------------------------------------------------------------------------
_nanojev_engine = None


def _get_nanojev_engine():
    global _nanojev_engine
    if _nanojev_engine is None:
        try:
            from .nanojev_engine import get_nanojev_engine
            _nanojev_engine = get_nanojev_engine()
            logger.info("NanoJev engine initialized (mode=%s)", _nanojev_engine.mode)
        except Exception as exc:
            logger.warning("Failed to initialize NanoJev engine: %s", exc)
            raise
    return _nanojev_engine


def _detect_mode() -> str:
    """Decide whether to use in-process, remote, or nanojev mode."""
    if LAYA_MODE == "inproc":
        return "inproc"
    if LAYA_MODE == "remote":
        return "remote"
    if LAYA_MODE == "nanojev":
        return "nanojev"
    # auto: try nanojev first, then remote, fall back to inproc
    try:
        from .nanojev_engine import NANOJEV_SERVER_URL
        resp = httpx.get(f"{NANOJEV_SERVER_URL}/health", timeout=1.0)
        if resp.status_code == 200:
            return "nanojev"
    except Exception:
        pass
    try:
        resp = httpx.get(f"{LAYA_ROUTER_URL}/health", timeout=2.0)
        if resp.status_code == 200:
            return "remote"
    except Exception:
        pass
    return "inproc"


# ---------------------------------------------------------------------------
# Remote proxy helpers
# ---------------------------------------------------------------------------
async def _remote_call(method: str, payload: dict) -> dict:
    """Call a Laya Router endpoint and return the JSON response."""
    url = f"{LAYA_ROUTER_URL}/v1/{method}"
    headers = {"Content-Type": "application/json"}
    if LAYA_API_TOKEN:
        headers["Authorization"] = f"Bearer {LAYA_API_TOKEN}"
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(url, json=payload, headers=headers)
    if resp.status_code != 200:
        raise HTTPException(
            status_code=resp.status_code,
            detail=f"Laya router error: {resp.text}",
        )
    return resp.json()


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.get("/status", response_model=LayaStatus)
async def status():
    """Check Laya availability and mode."""
    mode = _detect_mode()
    if mode == "nanojev":
        try:
            from .nanojev_engine import NANOJEV_SERVER_URL
            resp = httpx.get(f"{NANOJEV_SERVER_URL}/health", timeout=2.0)
            if resp.status_code == 200:
                return LayaStatus(available=True, mode="nanojev", backend="nanojev")
        except Exception:
            pass
        # NanoJev server not reachable, try other modes
        mode = _detect_mode_fallback()
    if mode == "remote":
        try:
            resp = httpx.get(f"{LAYA_ROUTER_URL}/health", timeout=2.0)
            data = resp.json()
            return LayaStatus(available=True, mode="remote", backend=data.get("runtime", "remote"))
        except Exception:
            mode = "inproc"
    if mode == "inproc":
        try:
            eng = _get_engine()
            return LayaStatus(available=True, mode="inproc", backend=eng.backend.name)
        except Exception:
            pass
    return LayaStatus(available=False, mode="unavailable", backend="unavailable")


def _detect_mode_fallback() -> str:
    """Fallback mode detection excluding nanojev."""
    try:
        resp = httpx.get(f"{LAYA_ROUTER_URL}/health", timeout=2.0)
        if resp.status_code == 200:
            return "remote"
    except Exception:
        pass
    return "inproc"


@router.post("/score")
async def score(req: ScoreReq):
    """Score a state against a question. Returns probability in [0, 1]."""
    mode = _detect_mode()
    t0 = time.perf_counter()
    if mode == "nanojev":
        nj = _get_nanojev_engine()
        val = nj.score(req.state, req.question)
        result = {"score": val}
    elif mode == "remote":
        result = await _remote_call("score", {"state": req.state, "question": req.question})
    else:
        eng = _get_engine()
        val = eng.score(req.state, req.question)
        result = {"score": val}
    result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    result["request_id"] = uuid.uuid4().hex
    result["mode"] = mode
    return result


@router.post("/choice")
async def choice(req: ChoiceReq):
    """Multi-choice: returns probability distribution over candidates."""
    mode = _detect_mode()
    t0 = time.perf_counter()
    if mode == "nanojev":
        nj = _get_nanojev_engine()
        dist = nj.choice(req.state, req.question, req.candidates)
        result = {"distribution": dist}
    elif mode == "remote":
        result = await _remote_call(
            "choice",
            {"state": req.state, "question": req.question, "candidates": req.candidates},
        )
    else:
        eng = _get_engine()
        dist = eng.choice(req.state, req.question, req.candidates)
        result = {"distribution": dist}
    result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    result["request_id"] = uuid.uuid4().hex
    result["mode"] = mode
    return result


@router.post("/boolean")
async def boolean(req: BooleanReq):
    """Yes/No judgement. Returns P(yes) in [0, 1]."""
    mode = _detect_mode()
    t0 = time.perf_counter()
    if mode == "nanojev":
        nj = _get_nanojev_engine()
        val = nj.boolean(req.state, req.question)
        result = {"answer": val >= 0.5, "confidence": val}
    elif mode == "remote":
        result = await _remote_call("boolean", {"state": req.state, "question": req.question})
    else:
        eng = _get_engine()
        val = eng.boolean(req.state, req.question)
        result = {"answer": val >= 0.5, "confidence": val}
    result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    result["request_id"] = uuid.uuid4().hex
    result["mode"] = mode
    return result


@router.post("/guard")
async def guard(req: GuardReq):
    """Three-in-one safety check: prompt-injection / toxic / PII probabilities."""
    mode = _detect_mode()
    t0 = time.perf_counter()
    if mode == "nanojev":
        nj = _get_nanojev_engine()
        g = nj.guard(req.state)
        result = {**g}
    elif mode == "remote":
        result = await _remote_call("guard", {"state": req.state})
    else:
        eng = _get_engine()
        g = eng.guard(req.state)
        result = {**g}
    result["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    result["request_id"] = uuid.uuid4().hex
    result["mode"] = mode
    return result


@router.post("/batch")
async def batch(req: BatchReq):
    """Batch inference: multiple methods in one request."""
    mode = _detect_mode()
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    for item in req.requests:
        try:
            if mode == "nanojev":
                nj = _get_nanojev_engine()
                if item.method == "score":
                    r = {"score": nj.score(item.state, item.question)}
                elif item.method == "choice":
                    r = {"distribution": nj.choice(item.state, item.question, item.candidates)}
                elif item.method == "boolean":
                    val = nj.boolean(item.state, item.question)
                    r = {"answer": val >= 0.5, "confidence": val}
                elif item.method == "guard":
                    r = nj.guard(item.state)
                else:
                    r = {"error": f"unknown method {item.method}"}
            elif mode == "remote":
                payload = {"state": item.state, "question": item.question}
                if item.method == "choice":
                    payload["candidates"] = item.candidates
                r = await _remote_call(item.method, payload)
            else:
                eng = _get_engine()
                if item.method == "score":
                    r = {"score": eng.score(item.state, item.question)}
                elif item.method == "choice":
                    r = {"distribution": eng.choice(item.state, item.question, item.candidates)}
                elif item.method == "boolean":
                    val = eng.boolean(item.state, item.question)
                    r = {"answer": val >= 0.5, "confidence": val}
                elif item.method == "guard":
                    r = eng.guard(item.state)
                else:
                    r = {"error": f"unknown method {item.method}"}
            results.append({"ok": True, "result": r})
        except Exception as exc:
            results.append({"ok": False, "error": str(exc)})
    return {
        "results": results,
        "count": len(results),
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "mode": mode,
    }