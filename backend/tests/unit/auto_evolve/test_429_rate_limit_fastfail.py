# -*- coding: utf-8 -*-
"""429限流快速失败 + 兜底熔断不破冷却直试——避免Ark限流期间空转浪费请求。

生产实测（2026-11-18 18:36）：
    Ark deepseek-v4-pro 持续 429 Too Many Requests，每次 _try_once 内
    3 次重试（间隔 2/4/6s）全 429 → chat() 设冷却窗 → 走兜底段 →
    兜底螺旋熔断跳过 → 破冷却直试主端点 → 又 429（再浪费 6-12s）→
    下一轮重复。每轮 chat() 浪费 ~12-24s 在注定失败的请求上。

修复 1（429 不重试）：
    429 是限流不是偶发错误，2-6s 重试间隔内 Ark 不会恢复。
    _try_once 遇 429 直接 break 返回，交给 chat() 冷却窗指数退避
    （30s→60s→120s→240s→300s cap）等待恢复。

修复 2（兜底熔断不破冷却直试）：
    兜底螺旋熔断跳过时，主端点必然在冷却中（刚失败或上轮冷却窗内），
    破冷却直试 = 必败请求。直接返回空，让 rsi_loop 快速跳过本轮，
    等冷却窗结束后自然重试主端点。
"""
from __future__ import annotations

import io
import json
import time
import urllib.error
import urllib.request

import pytest


def _make_client(model="test-model", **kwargs):
    """构造 LlmClient 实例（不发起网络请求）。"""
    from auto_evolve.engine.llm_rsi import LlmClient

    return LlmClient(
        base_url="http://localhost:1234/v1",
        model=model,
        api_key="",
        **kwargs,
    )


class _IterLines:
    """模拟 SSE 响应的行迭代器。"""

    def __init__(self, lines):
        self._lines = list(lines)

    def __iter__(self):
        return iter(self._lines)


# ════════════════════════════════════════════════════════════
# 修复 1：429 限流不重试
# ════════════════════════════════════════════════════════════


class Test429NoRetry:
    """429 限流时 _try_once 只发 1 次请求，不重试。"""

    def test_429_single_request_no_retry(self, monkeypatch):
        """429 只发 1 次请求即返回（原为 max_retries+1 次）。"""
        c = _make_client(max_retries=2)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            raise urllib.error.HTTPError(
                "http://test", 429, "Too Many Requests", {}, io.BytesIO(b"")
            )

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == ""
        assert ok is False
        assert limit is True  # 429 → limit_hit
        assert call_count == 1  # 429 不重试，只发 1 次

    def test_500_still_retries(self, monkeypatch):
        """5xx 服务端错误仍正常重试（修复只针对 429）。"""
        c = _make_client(max_retries=2)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            raise urllib.error.HTTPError(
                "http://test", 503, "Service Unavailable", {}, io.BytesIO(b"")
            )

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == ""
        assert ok is False
        assert limit is True  # 5xx → limit_hit
        assert call_count == 3  # 5xx 仍重试 max_retries+1 次

    def test_429_then_success_no_retry_needed(self, monkeypatch):
        """429 后 Ark 恢复的场景由 chat() 冷却窗处理，_try_once 单次 429 即返回。"""
        c = _make_client(max_retries=3)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            raise urllib.error.HTTPError(
                "http://test", 429, "Too Many Requests", {}, io.BytesIO(b"")
            )

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        # 即使 max_retries=3，429 也只发 1 次
        assert call_count == 1
        assert limit is True


# ════════════════════════════════════════════════════════════
# 修复 2：兜底熔断跳过时不破冷却直试主端点
# ════════════════════════════════════════════════════════════


class TestSpiralBreakNoMainRetry:
    """兜底螺旋熔断跳过时直接返回空，不破冷却直试主端点。"""

    def _make_client_with_fallback(self, monkeypatch):
        from auto_evolve.engine.llm_rsi import LlmClient
        monkeypatch.setenv("YZT_LLM_FALLBACK_BASE_URL", "http://fb:1234/v1")
        monkeypatch.setenv("YZT_LLM_FALLBACK_MODEL", "fb-model")
        monkeypatch.setenv("YZT_LLM_FALLBACK_API_KEY", "")
        return LlmClient(
            base_url="http://main:1234/v1",
            model="main-model",
            api_key="",
        )

    def test_spiral_break_returns_empty_no_main_call(self, monkeypatch):
        """兜底熔断中 + 主端点冷却中 → 直接返回空，不直试主端点。"""
        from auto_evolve.engine import llm_rsi as mod

        c = self._make_client_with_fallback(monkeypatch)
        # 清理模块级共享状态
        monkeypatch.setattr(mod, "_LLM_FAIL_SCOPES", {})
        # 模拟主端点冷却中
        st = c._fail_state
        st["cooldown_until"] = time.time() + 300
        st["fail_count"] = 3
        # 模拟兜底熔断中
        c._fallback_spiral_count = 2
        c._fallback_spiral_until = time.time() + 600

        try_once_calls = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            try_once_calls.append(model)
            return "", False, True

        def _fake_is_available(base_url="", model="", api_key=None):
            return True  # 兜底活着

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        monkeypatch.setattr(c, "is_available", _fake_is_available)

        reply = c.chat([{"role": "user", "content": "hi"}])
        assert reply == ""
        # 关键断言：不直试主端点（熔断跳过时不破冷却）
        assert try_once_calls == []

    def test_fallback_no_output_still_retries_main(self, monkeypatch):
        """兜底无产出但未熔断 → 仍破冷却直试主端点（保持原逻辑）。"""
        from auto_evolve.engine import llm_rsi as mod

        c = self._make_client_with_fallback(monkeypatch)
        monkeypatch.setattr(mod, "_LLM_FAIL_SCOPES", {})
        # 主端点冷却中
        st = c._fail_state
        st["cooldown_until"] = time.time() + 300
        # 兜底未熔断
        c._fallback_spiral_count = 0
        c._fallback_spiral_until = 0.0

        try_once_calls = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            try_once_calls.append(model)
            if model == "fb-model":
                return "", False, False  # 兜底无产出
            return "main reply", True, False  # 主端点成功

        def _fake_is_available(base_url="", model="", api_key=None):
            return True

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        monkeypatch.setattr(c, "is_available", _fake_is_available)

        reply = c.chat([{"role": "user", "content": "hi"}])
        assert reply == "main reply"
        # 兜底 + 主端点破冷却直试
        assert try_once_calls == ["fb-model", "main-model"]

    def test_fallback_dead_still_retries_main_once(self, monkeypatch):
        """兜底探活失败（未走熔断检查）→ 仍破冷却直试主端点 1 次。

        兜底死了不走 _should_skip_fallback 检查，落到破冷却直试。
        在修复 1 的加持下（429 只发 1 次），浪费可控（~2s 而非 6-12s）。
        """
        from auto_evolve.engine import llm_rsi as mod

        c = self._make_client_with_fallback(monkeypatch)
        monkeypatch.setattr(mod, "_LLM_FAIL_SCOPES", {})
        st = c._fail_state
        st["cooldown_until"] = time.time() + 300
        # 兜底死了（不走熔断检查）
        c._fallback_spiral_count = 2
        c._fallback_spiral_until = time.time() + 600

        try_once_calls = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            try_once_calls.append(model)
            return "", False, True

        def _fake_is_available(base_url="", model="", api_key=None):
            return False  # 兜底死了

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        monkeypatch.setattr(c, "is_available", _fake_is_available)

        reply = c.chat([{"role": "user", "content": "hi"}])
        assert reply == ""
        # 兜底死了 → 仍破冷却直试主端点（1 次）
        assert try_once_calls == ["main-model"]