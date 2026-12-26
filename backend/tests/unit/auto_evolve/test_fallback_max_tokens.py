# -*- coding: utf-8 -*-
"""兜底端点 max_tokens 封顶 TDD 测试。

问题：主模型 kilo-auto/free 是推理型，chat() 动态预算把 max_tokens
提升到 58982（ctx=131072×45%）。KILO 失败切兜底 LM Studio
（lfm3-1.7b-claude-code-abliterated）时，58982 原样传给 1.7B 小模型，
导致其无限制漫游——实测 139s 产出 3431+ tokens 仍在继续，最终产出
还被 API 回归门拒绝（整文件重生成），整轮白耗数分钟。

修复：兜底模型非推理型时封顶 max_tokens（默认 8192，环境变量
YZT_LLM_FALLBACK_MAX_TOKENS 可覆盖）。
"""
from __future__ import annotations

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


def _make_client_with_fallback(monkeypatch, fallback_model="lfm3-1.7b-claude-code-abliterated"):
    """构造带兜底配置的 LlmClient。"""
    monkeypatch.setenv("YZT_LLM_FALLBACK_BASE_URL", "http://127.0.0.1:1234/v1")
    monkeypatch.setenv("YZT_LLM_FALLBACK_MODEL", fallback_model)
    monkeypatch.setenv("YZT_LLM_FALLBACK_API_KEY", "")
    return _make_client()


class TestComputeFallbackMaxTokens:
    """_compute_fallback_max_tokens：兜底端点 max_tokens 封顶逻辑。"""

    def test_non_thinking_fallback_capped(self, monkeypatch):
        """主模型推理型(58982) → 兜底lfm3-1.7b非推理型 → 封顶8192。"""
        c = _make_client_with_fallback(monkeypatch)
        assert c._compute_fallback_max_tokens(58982) == 8192

    def test_thinking_fallback_keeps_budget(self, monkeypatch):
        """推理型兜底(qwythos) 吃独立封顶，默认 8192（与主端点预算解耦）。

        12-06 生产实证：t1/qwythos 这类推理模型拿到 58982 预算后
        reasoning 以 ~10 tok/s 无节制漫游、content=0 十余分钟。
        旧契约「推理型永不封顶」已作废。
        """
        c = _make_client_with_fallback(monkeypatch, fallback_model="qwythos-9b")
        assert c._compute_fallback_max_tokens(58982) == 8192

    def test_kilo_free_fallback_is_thinking(self, monkeypatch):
        """kilo-auto/free 作为推理型兜底同样吃独立封顶。"""
        c = _make_client_with_fallback(monkeypatch, fallback_model="kilo-auto/free")
        assert c._compute_fallback_max_tokens(58982) == 8192

    def test_thinking_env_override(self, monkeypatch):
        """YZT_LLM_FALLBACK_THINKING_MAX_TOKENS 独立覆盖推理型封顶。"""
        monkeypatch.setenv("YZT_LLM_FALLBACK_THINKING_MAX_TOKENS", "4096")
        c = _make_client_with_fallback(monkeypatch, fallback_model="t1")
        assert c._compute_fallback_max_tokens(58982) == 4096

    def test_thinking_env_does_not_inflate(self, monkeypatch):
        """推理型封顶大于请求预算时不膨胀。"""
        monkeypatch.setenv("YZT_LLM_FALLBACK_THINKING_MAX_TOKENS", "32768")
        c = _make_client_with_fallback(monkeypatch, fallback_model="t1")
        assert c._compute_fallback_max_tokens(4096) == 4096

    def test_below_cap_unchanged(self, monkeypatch):
        """主模型非推理型(max_tokens=4096 < 8192) → 保持原值不膨胀。"""
        c = _make_client_with_fallback(monkeypatch)
        assert c._compute_fallback_max_tokens(4096) == 4096

    def test_env_override_cap(self, monkeypatch):
        """YZT_LLM_FALLBACK_MAX_TOKENS=4096 覆盖默认封顶值。"""
        monkeypatch.setenv("YZT_LLM_FALLBACK_MAX_TOKENS", "4096")
        c = _make_client_with_fallback(monkeypatch)
        assert c._compute_fallback_max_tokens(58982) == 4096

    def test_env_override_does_not_inflate(self, monkeypatch):
        """环境变量封顶值(32768) > max_tokens(4096) 时不膨胀。"""
        monkeypatch.setenv("YZT_LLM_FALLBACK_MAX_TOKENS", "32768")
        c = _make_client_with_fallback(monkeypatch)
        assert c._compute_fallback_max_tokens(4096) == 4096

    def test_invalid_env_falls_back(self, monkeypatch):
        """YZT_LLM_FALLBACK_MAX_TOKENS=abc → 回退默认8192。"""
        monkeypatch.setenv("YZT_LLM_FALLBACK_MAX_TOKENS", "abc")
        c = _make_client_with_fallback(monkeypatch)
        assert c._compute_fallback_max_tokens(58982) == 8192

    def test_no_fallback_model_unchanged(self, monkeypatch):
        """未配置兜底模型 → 原样返回（不封顶）。"""
        monkeypatch.delenv("YZT_LLM_FALLBACK_BASE_URL", raising=False)
        monkeypatch.delenv("YZT_LLM_FALLBACK_MODEL", raising=False)
        c = _make_client()
        assert c._compute_fallback_max_tokens(58982) == 58982