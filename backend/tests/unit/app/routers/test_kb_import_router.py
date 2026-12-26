# -*- coding: utf-8 -*-
"""kb_import router tests (stateless: no manager needed)."""

import io

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

DIALOGUE = (
    "客户: 这件外套有黑色M码吗？\n"
    "客服: 有的，黑色M码现货，48小时内发货。\n"
    "客户: 运费多少钱？\n"
    "客服: 满99元包邮。\n"
)


@pytest.fixture
def app(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    from yanzhiti.app.routers.kb_import import router as kb_import_router

    application = FastAPI()
    application.include_router(kb_import_router, prefix="/api")
    return application


@pytest.fixture
def client(app):
    return TestClient(app)


def _upload(client, content: str, name: str):
    return client.post(
        "/api/kb-import/parse",
        files={"file": (name, io.BytesIO(content.encode("utf-8")), "text/plain")},
    )


def test_parse_txt_returns_candidates(client):
    resp = _upload(client, DIALOGUE, "chat.txt")
    assert resp.status_code == 200
    data = resp.json()
    assert data["file_type"] == "txt_dialogue"
    assert data["candidate_count"] >= 2
    first = data["candidates"][0]
    assert {"question", "answer", "confidence", "source"} <= set(first)


def test_parse_masks_pii(client):
    content = "客户: 能发 13812345678 这个号吗？\n客服: 可以备注手机号。\n"
    data = _upload(client, content, "c.txt").json()
    assert data["candidate_count"] == 1
    assert "13812345678" not in data["candidates"][0]["question"]


def test_parse_rejects_oversize(client, monkeypatch):
    from yanzhiti.app.routers import kb_import as mod

    monkeypatch.setattr(mod, "MAX_UPLOAD_BYTES", 10)
    big = "x" * 100
    resp = _upload(client, big, "big.txt")
    assert resp.status_code == 413


def test_parse_gbk_fallback(client):
    raw = DIALOGUE.encode("gbk")
    resp = client.post(
        "/api/kb-import/parse",
        files={"file": ("chat.txt", io.BytesIO(raw), "text/plain")},
    )
    assert resp.status_code == 200
    assert resp.json()["candidate_count"] >= 2


def test_commit_writes_pack(client):
    payload = {
        "pack": "测试包",
        "entries": [
            {"question": "怎么退货？", "answer": "7天无理由。", "source": "手动"},
            {"question": "发什么快递", "answer": "中通。"},
        ],
    }
    resp = client.post("/api/kb-import/commit", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    assert data["committed"] == 2
    assert any("知识条目" in f for f in data["written_files"])


def test_commit_rejects_empty_entries(client):
    resp = client.post("/api/kb-import/commit", json={"pack": "x", "entries": []})
    assert resp.status_code == 400


def test_commit_invalid_confidence_downgraded(client):
    resp = client.post(
        "/api/kb-import/commit",
        json={
            "pack": "x",
            "entries": [{"question": "q?", "answer": "a", "confidence": "瞎写"}],
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["committed"] == 1


def test_list_packs_empty_then_one(client):
    assert client.get("/api/kb-import/packs").json() == []
    client.post(
        "/api/kb-import/commit",
        json={"pack": "p9", "entries": [{"question": "q1?", "answer": "a1"}]},
    )
    packs = client.get("/api/kb-import/packs").json()
    assert "p9" in packs
