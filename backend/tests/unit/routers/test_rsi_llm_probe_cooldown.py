# -*- coding: utf-8 -*-
"""Regression: RSI LLM 探活失败后要有冷却，别让每个请求都探 30 秒。

`_ensure_engine()` 每次被调用都会跑 `_inject_rsi_llm()`；`/api/rsi/status`
又被前端高频轮询。端点不可达时 `LlmClient.is_available()` 会做 3 次 10s 超时
的探测（实测一次 /api/rsi/status 要 8~30s，还同步阻塞事件循环）。
"""
from __future__ import annotations

from yanzhiti.app.routers import rsi


class _FakeClient:
    base_url = "http://127.0.0.1:9/v1"
    model = "fake-model"
    api_key = ""

    def __init__(self):
        self.calls = 0

    def is_available(self) -> bool:
        self.calls += 1
        return False


class _DummyExecutor:
    llm = None
    base_executor = None


class _FakeLoop:
    _adapter = None
    _executor = _DummyExecutor()
    _mentor_goal = ""

    def set_adapter(self, adapter):  # pragma: no cover - 本用例不会走到
        self._adapter = adapter


class _FakeEngine:
    def __init__(self):
        self.rsi_loop = _FakeLoop()
        self.evo_state = None


def test_failed_llm_probe_is_cooled_down(monkeypatch):
    monkeypatch.setattr(rsi, "_llm_probe_failed", {})
    client = _FakeClient()
    monkeypatch.setattr(rsi, "_resolve_rsi_llm_client", lambda: client)
    engine = _FakeEngine()

    rsi._inject_rsi_llm(engine)
    assert client.calls == 1, "首次调用应真的探一次活"

    rsi._inject_rsi_llm(engine)
    rsi._inject_rsi_llm(engine)
    assert client.calls == 1, "冷却期内不该再重复探活"


def test_successful_probe_clears_failure_mark(monkeypatch):
    monkeypatch.setattr(rsi, "_llm_probe_failed", {})

    class _OkClient(_FakeClient):
        def is_available(self) -> bool:
            self.calls += 1
            return True

    client = _OkClient()
    monkeypatch.setattr(rsi, "_resolve_rsi_llm_client", lambda: client)
    engine = _FakeEngine()
    key = rsi._llm_probe_key(client)
    rsi._llm_probe_failed[key] = 0.0  # 历史失败记录（已过期）

    rsi._inject_rsi_llm(engine)
    assert client.calls == 1
    assert key not in rsi._llm_probe_failed
