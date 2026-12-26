# -*- coding: utf-8 -*-
"""FastAPI integration tests for the memory router endpoints backing the
cross-customer industry flywheel (护城河之一).
"""
# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.app.routers.memory import router as memory_router


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    root = tmp_path / "data"
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(root))
    return root


@pytest.fixture
def client(data_root):
    app = FastAPI()
    app.include_router(memory_router, prefix="/api")
    return TestClient(app)


def test_industry_contribute_then_list(client, data_root):
    ws = data_root / "workspaces" / "acme"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(
        "用户偏好先让法务过目\n账号 admin 端口 22\n", encoding="utf-8"
    )

    resp = client.post(
        "/api/memory/industry/contribute",
        json={"workspace": "acme", "industry": "legal"},
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 1  # only the de-identified pattern

    listing = client.get("/api/memory/industry/list").json()
    assert listing["industries"] == ["legal"]


def test_industry_contribute_absorbs_facts(client, data_root):
    ws = data_root / "workspaces" / "acme"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(
        "用户偏好先让法务过目\n账号 admin 端口 22 地址北京\n", encoding="utf-8"
    )
    client.post(
        "/api/memory/industry/contribute",
        json={"workspace": "acme", "industry": "legal"},
    )
    schema = client.get("/api/memory/industry/legal").json()["schema"]
    assert "先让法务过目" in schema
    assert "admin" not in schema and "22" not in schema and "北京" not in schema


def test_industry_search_and_metrics(client, data_root):
    ws = data_root / "workspaces" / "acme"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(
        "每次流程先起草再审批\n", encoding="utf-8"
    )
    client.post(
        "/api/memory/industry/contribute",
        json={"workspace": "acme", "industry": "legal"},
    )

    search = client.get(
        "/api/memory/industry/search", params={"industry": "legal", "query": "审批"}
    ).json()
    assert any("审批" in h for h in search["results"])

    metrics = client.get("/api/memory/industry/metrics").json()
    # no hits recorded yet -> empty metrics map (frontend tolerates missing keys)
    assert metrics["metrics"] == {}


def test_industry_contribute_missing_workspace(client, data_root):
    resp = client.post(
        "/api/memory/industry/contribute",
        json={"workspace": "ghost", "industry": "legal"},
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 0
