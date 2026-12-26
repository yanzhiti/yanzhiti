# -*- coding: utf-8 -*-
"""Tests for embodiment agent tools and REST router."""

# pylint: disable=redefined-outer-name,protected-access

import asyncio
import json

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from yanzhiti.agents.tools.embodiment import (
    look_and_remember,
    recall_scenes,
    start_watching,
    stop_watching,
    what_changed,
)
from yanzhiti.embodiment import scene_memory
from yanzhiti.embodiment.watcher import EmbodimentWatcher
from yanzhiti.app.routers.embodiment import router


@pytest.fixture(autouse=True)
def _mem_dir(tmp_path, monkeypatch):
    scene_memory.set_memory_dir(tmp_path / "mem")
    monkeypatch.setattr(
        "yanzhiti.embodiment.perception.capture_frame",
        lambda index=0, **kw: np.full((240, 320, 3), 90, dtype=np.uint8),
    )
    monkeypatch.setattr(
        "yanzhiti.embodiment.describe.describe_image",
        _fake_describe,
    )
    EmbodimentWatcher._instance = None
    yield
    scene_memory.set_memory_dir(None)
    EmbodimentWatcher._instance = None


async def _fake_describe(image_path, prompt="", **kwargs):
    return "画面中有一张桌子和一个杯子"


class TestLookAndRemember:
    def test_returns_image_and_stores_memory(self, tmp_path):
        chunk = asyncio.run(look_and_remember("桌上有什么"))
        assert chunk.state.value == "success"
        assert str(chunk.content[0].source.url).startswith("file://")
        payload = json.loads(chunk.content[1].text)
        assert payload["ok"] is True
        assert "桌子和一个杯子" in payload["description"]
        assert payload["memory"]["scenes"] == 1

    def test_describe_failure_still_stores(self, tmp_path, monkeypatch):
        from yanzhiti.embodiment.describe import DescribeError

        async def _boom(image_path, prompt="", **kw):
            raise DescribeError("no provider")

        monkeypatch.setattr(
            "yanzhiti.embodiment.describe.describe_image",
            _boom,
        )
        chunk = asyncio.run(look_and_remember())
        payload = json.loads(chunk.content[1].text)
        assert payload["ok"] is True
        assert payload["description"] == ""
        assert "no provider" in payload["message"]
        assert scene_memory.memory_stats()["scenes"] == 1


class TestRecallAndEvents:
    def test_recall_by_query(self):
        scene_memory.append_record(kind="scene", description="白板上有公式")
        scene_memory.append_record(kind="scene", description="空走廊")
        chunk = asyncio.run(recall_scenes(query="白板"))
        payload = json.loads(chunk.content[0].text)
        assert payload["count"] == 1
        assert "白板上有公式" in payload["records"][0]["description"]

    def test_what_changed_lists_events(self):
        scene_memory.append_record(kind="event", description="有人进入", diff=30)
        chunk = asyncio.run(what_changed())
        payload = json.loads(chunk.content[0].text)
        assert payload["count"] == 1
        assert payload["events"][0]["description"] == "有人进入"


class TestWatchTools:
    def test_start_and_stop(self):
        async def _scenario():
            started = json.loads(
                (await start_watching(interval=2.0)).content[0].text,
            )
            again = json.loads((await start_watching()).content[0].text)
            stopped = json.loads((await stop_watching()).content[0].text)
            return started, again, stopped

        started, again, stopped = asyncio.run(_scenario())
        assert started["ok"] is True
        assert started["watcher"]["running"] is True
        assert again["ok"] is False
        assert stopped["ok"] is True


# ─── REST router ────────────────────────────────────────────────────────────


@pytest.fixture
def client():
    app = FastAPI()
    # Mirror production: routers are mounted under /api.
    app.include_router(router, prefix="/api")
    # Context manager keeps ONE event loop across requests, so the
    # watcher singleton stays alive between calls.
    with TestClient(app) as c:
        yield c


class TestEmbodimentRouter:
    def test_status(self, client):
        body = client.get("/api/embodiment/status").json()
        assert "watcher" in body and "memory" in body
        assert "vlm_available" in body

    def test_watch_start_stop(self, client):
        resp = client.post(
            "/api/embodiment/watch/start",
            json={"interval": 2.0, "sensitivity": 10},
        )
        assert resp.status_code == 200
        assert resp.json()["running"] is True
        resp = client.post("/api/embodiment/watch/start", json={})
        assert resp.status_code == 409
        resp = client.post("/api/embodiment/watch/stop")
        assert resp.status_code == 200
        assert resp.json()["running"] is False

    def test_memories_endpoint(self, client):
        scene_memory.append_record(kind="scene", description="办公室场景")
        resp = client.get("/api/embodiment/memories", params={"query": "办公室"})
        body = resp.json()
        assert body["ok"] is True and body["count"] == 1

    def test_memories_kind_validation(self, client):
        resp = client.get("/api/embodiment/memories", params={"kind": "bogus"})
        assert resp.status_code == 422

    def test_snap(self, client):
        resp = client.post("/api/embodiment/snap", json={"describe": True})
        body = resp.json()
        assert body["ok"] is True
        assert "桌子和一个杯子" in body["record"]["description"]
        frame = client.get(body["frame_url"])
        assert frame.status_code == 200
        assert frame.headers["content-type"] == "image/jpeg"

    def test_frame_traversal_blocked(self, client):
        resp = client.get("/api/embodiment/frames/..%2Fsecret.txt")
        assert resp.status_code in (404, 400)
