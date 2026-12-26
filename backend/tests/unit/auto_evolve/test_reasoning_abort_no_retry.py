# -*- coding: utf-8 -*-
"""reasoning 中止后 _try_once 不重试——避免同参数螺旋浪费 max_retries×117s。

生产实测（2026-11-17 19:36-19:49）：KILO 429 配额耗尽期间，daemon 切到
yanzhiti1.0-mini 兜底。该 4B 模型在复杂进化 prompt 上 reasoning 螺旋：
117s 烧穿 8192×85%≈6963 token 预算 → token>85% 中止 → _try_once 以同参数
重试 → 同样螺旋。max_retries=2 → 3 次尝试 × 117s ≈ 351s/调用纯浪费。

根因：reasoning 中止不是偶发错误，而是模型在当前 max_tokens 预算下
**确定性**无法完成推理+产出 content。同参数重试必然复现同样螺旋。

修复：_try_once 内部跟踪 reasoning 中止标志，中止后直接返回空，
不再以同参数重试。HTTP 5xx/网络错误仍正常重试；429 限流自
2026-11-18 起不重试（交给冷却窗指数退避，详见 test_429_rate_limit_fastfail）。
"""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request

import pytest


def _make_client(**kwargs):
    """构造 LlmClient 实例（不发起网络请求）。"""
    from auto_evolve.engine.llm_rsi import LlmClient

    return LlmClient(
        base_url="http://localhost:1234/v1",
        model="test-model",
        api_key="",
        **kwargs,
    )


class _FakeSSE:
    """模拟 SSE 流式响应。

    only_reasoning=True 时只产 reasoning_content（触发中止）；
    only_reasoning=False 时产少量 content（正常成功）。
    """

    def __init__(self, only_reasoning=True, reasoning_chars=8000, content_text="ok"):
        self._lines: list[str] = []
        if only_reasoning:
            chunk_size = 200
            for i in range(0, reasoning_chars, chunk_size):
                n = min(chunk_size, reasoning_chars - i)
                delta = {"reasoning_content": "x" * n}
                self._lines.append(
                    f"data: {json.dumps({'choices': [{'delta': delta}]})}\n"
                )
        else:
            self._lines.append(
                f"data: {json.dumps({'choices': [{'delta': {'content': content_text}}]})}\n"
            )
            self._lines.append(
                f"data: {json.dumps({'choices': [{'finish_reason': 'stop'}]})}\n"
            )
        self._lines.append("data: [DONE]\n")

    def __iter__(self):
        for line in self._lines:
            yield line.encode("utf-8")

    def close(self):
        pass


class TestTryOnceNoRetryOnReasoningAbort:
    """reasoning 中止后 _try_once 应立即返回，不以同参数重试。"""

    @pytest.fixture(autouse=True)
    def _reset_fail_scopes(self):
        """清空模块级熔断状态，避免跨测试冷却泄漏。"""
        from auto_evolve.engine.llm_rsi import _LLM_FAIL_LOCK, _LLM_FAIL_SCOPES

        with _LLM_FAIL_LOCK:
            _LLM_FAIL_SCOPES.clear()
        yield
        with _LLM_FAIL_LOCK:
            _LLM_FAIL_SCOPES.clear()

    def test_token_abort_no_retry(self, monkeypatch):
        """token>85% 中止后 urlopen 只被调用 1 次（不重试）。

        8000 chars reasoning → est 4000 tokens > 4096×0.85=3481 → token abort。
        修复前：重试 3 次（max_retries=2），每次同样螺旋。
        修复后：第 1 次中止即返回。
        """
        c = _make_client(max_retries=2)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            return _FakeSSE(only_reasoning=True, reasoning_chars=8000)

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == ""
        assert ok is False
        assert call_count == 1  # 关键：只调用 1 次，没有重试

    def test_time_abort_no_retry(self, monkeypatch):
        """time>timeout 中止后 urlopen 只被调用 1 次（不重试）。

        设置极短超时 + 足量 reasoning → 时间维度中止。
        """
        c = _make_client(max_retries=2)
        c._reasoning_only_timeout = 0.0  # 极短 → 任何 elapsed 都触发
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            # 500 chars → est 250 tokens > 200 → 配合极短超时触发 time abort
            return _FakeSSE(only_reasoning=True, reasoning_chars=500)

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == ""
        assert ok is False
        assert call_count == 1

    def test_http_error_still_retries(self, monkeypatch):
        """HTTP 429 不重试（2026-11-18 修复：限流交给冷却窗指数退避）。

        原：429 重试 max_retries+1 次（2/4/6s 间隔），Ark 限流期间
            3 次全 429 纯浪费请求。
        现：429 只发 1 次即返回 limit_hit，由 chat() 冷却窗
            （30s→300s 指数退避）等待恢复。
        """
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

    def test_success_still_returns(self, monkeypatch):
        """正常 content 产出不受修复影响。"""
        c = _make_client(max_retries=2)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            return _FakeSSE(only_reasoning=False, content_text="hello world")

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == "hello world"
        assert ok is True
        assert call_count == 1

    def test_finish_length_without_abort_still_retries(self, monkeypatch):
        """finish=length 但未触发早期中止时仍重试（区分中止与自然截断）。

        模型可能刚好在 max_tokens 边界自然截断（finish=length），
        但 reasoning 未达 85% 阈值、elapsed 未超时——这种情况重试
        可能有效（下次可能更早产出 content），不应被修复误伤。
        """
        c = _make_client(max_retries=2)
        call_count = 0

        def _fake_urlopen(req, timeout=None):
            nonlocal call_count
            call_count += 1
            # 少量 reasoning + finish=length：reasoning_est=100 < 3481，
            # elapsed≈0 < 45 → 不触发中止，但 finish=length → 判失败
            lines = [
                f"data: {json.dumps({'choices': [{'delta': {'reasoning_content': 'x' * 200}}]})}\n",
                f"data: {json.dumps({'choices': [{'finish_reason': 'length'}]})}\n",
                "data: [DONE]\n",
            ]
            return _FakeSSE.__new__(_FakeSSE) if False else _IterLines(lines)

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        monkeypatch.setattr("time.sleep", lambda s: None)

        reply, ok, limit = c._try_once(
            "http://localhost:1234/v1", "test-model", "",
            [{"role": "user", "content": "hi"}], 0.3, 4096,
        )
        assert reply == ""
        assert ok is False
        # 关键：未触发中止的 finish=length 仍重试 3 次
        assert call_count == 3


class _IterLines:
    """简单的行迭代器（用于自定义 SSE 行序列）。"""

    def __init__(self, lines):
        self._lines = lines

    def __iter__(self):
        for line in self._lines:
            yield line.encode("utf-8")

    def close(self):
        pass