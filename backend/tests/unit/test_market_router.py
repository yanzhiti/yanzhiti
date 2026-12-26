# -*- coding: utf-8 -*-
"""FastAPI integration tests for the market router endpoints that back the
three moat features: SOP execution and usage metering (护城河之二/之三).
"""
# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.market import router as market_router


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    root = tmp_path / "data"
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(root))
    return root


@pytest.fixture
def client(data_root):
    app = FastAPI()
    app.include_router(market_router, prefix="/api")
    return TestClient(app)


def test_metering_endpoint_empty(client):
    resp = client.get("/api/market/metering")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_sop_list_endpoint(client):
    resp = client.get("/api/market/sop/list")
    assert resp.status_code == 200
    slugs = resp.json()["sops"]
    assert "contract-approval" in slugs


def test_sop_run_endpoint_executes_and_meters(client, data_root):
    # run an SOP with a simulated human-review callback (router uses a default
    # approval callback, so we just verify it completes + records metering)
    resp = client.post(
        "/api/market/sop/run",
        json={"sop_slug": "contract-approval", "inputs": {"doc": "x"}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "done"
    assert len(body["stage_results"]) == 3

    # the run must have produced a metering record keyed by the sop skill
    m = client.get("/api/market/metering").json()
    assert m["total"] >= 1
    assert m["by_skill"].get("contract-approval") == m["total"]


def test_sop_run_unknown_slug_returns_404(client):
    resp = client.post(
        "/api/market/sop/run",
        json={"sop_slug": "no-such-sop", "inputs": {}},
    )
    assert resp.status_code == 404


def test_metering_records_across_modes(client, data_root):
    # manually seed two usage records via the in-process API used by the router
    from yanzhiti.market.metering import record_usage

    record_usage("contract-approval", "u1", "legal", "sop", True)
    record_usage("some-tool", "u2", None, "tool", False)

    m = client.get("/api/market/metering").json()
    assert m["total"] == 2
    assert m["by_mode"]["sop"] == 1
    assert m["by_mode"]["tool"] == 1
    assert m["success_rate"] == pytest.approx(0.5)
