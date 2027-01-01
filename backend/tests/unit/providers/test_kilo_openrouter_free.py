# -*- coding: utf-8 -*-
"""Unit tests for Kilo / OpenRouter free-model discovery.

Both providers publish free models with the ``:free`` id suffix (NOT the
``-free`` suffix used by OpenCode). They must inherit ``_FreeSuffixProviderMixin``
and override ``_free_suffix()`` to return ``":free"`` so live discovery flags
those models and the free-fallback chain works.
"""

from yanzhiti.providers.provider_manager import (
    PROVIDER_KILO,
    PROVIDER_OPENROUTER,
)


class TestKiloFreeModelDetection:
    """Kilo Code free models carry the ``:free`` suffix."""

    def test_kilo_free_suffix_is_colon_free(self):
        """Kilo must override the mixin default '-free' with ':free'.

        Kilo 同时接受逐模型 ``:free`` 和官方自动路由 ``/free`` 两种后缀，
        所以返回的是二元组（包含 ``:free`` 即可）。
        """
        suffixes = PROVIDER_KILO._free_suffix()
        assert ":free" in suffixes
        assert "/free" in suffixes

    def test_kilo_inherits_free_mixin(self):
        """Kilo must expose the free-fallback chain / discovery methods."""
        assert callable(getattr(PROVIDER_KILO, "free_fallback_chain", None))
        assert getattr(PROVIDER_KILO, "support_model_discovery", False) is True

    def _fake_client(self, rows):
        class _Row:
            def __init__(self, rid):
                self.id = rid

        class _Models:
            async def list(self, timeout=5):
                class _Payload:
                    data = [_Row(r) for r in rows]

                return _Payload()

        class _Client:
            models = _Models()

        return _Client()

    def test_kilo_fetch_models_marks_colon_free(self, monkeypatch):
        """Live /v1/models rows ending in ':free' are flagged is_free."""
        import asyncio

        # 默认只返回免费模型；本用例还要校验付费那条 is_free=False。
        monkeypatch.setenv("FREE_PROVIDER_KEEP_ALL", "1")
        provider = PROVIDER_KILO.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "deepseek/deepseek-v3.1:free",
                "openai/gpt-4o",  # paid, not free
            ]
        )
        models = asyncio.run(provider.fetch_models())
        by_id = {m.id: m for m in models}
        assert by_id["nvidia/nemotron-3-ultra-550b-a55b:free"].is_free is True
        assert by_id["deepseek/deepseek-v3.1:free"].is_free is True
        assert by_id["openai/gpt-4o"].is_free is False

    def test_kilo_free_fallback_chain_orders_by_priority(self):
        """free_fallback_chain() returns ':free' ids ordered by priority."""
        import asyncio

        provider = PROVIDER_KILO.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                "qwen/qwen3-30b:free",
                "deepseek/deepseek-v3.1:free",
                "nvidia/nemotron-3-ultra-550b-a55b:free",
            ]
        )
        asyncio.run(provider.fetch_models())
        chain = provider.free_fallback_chain()
        assert all(c.endswith(":free") for c in chain)
        # Priority order: nemotron, deepseek, llama, qwen
        assert chain.index("nvidia/nemotron-3-ultra-550b-a55b:free") < chain.index(
            "qwen/qwen3-30b:free"
        )


class TestOpenRouterFreeModelDetection:
    """OpenRouter free models carry the ``:free`` suffix."""

    def test_openrouter_free_suffix_is_colon_free(self):
        assert PROVIDER_OPENROUTER._free_suffix() == ":free"

    def test_openrouter_inherits_free_mixin(self):
        assert callable(getattr(PROVIDER_OPENROUTER, "free_fallback_chain", None))
        assert getattr(PROVIDER_OPENROUTER, "support_model_discovery", False) is True

    def _fake_client(self, rows):
        class _Row:
            def __init__(self, rid):
                self.id = rid

        class _Models:
            async def list(self, timeout=5):
                class _Payload:
                    data = [_Row(r) for r in rows]

                return _Payload()

        class _Client:
            models = _Models()

        return _Client()

    def test_openrouter_fetch_models_marks_colon_free(self):
        """Live /v1/models rows ending in ':free' are flagged is_free."""
        import asyncio

        provider = PROVIDER_OPENROUTER.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                "meta-llama/llama-3.1-8b-instruct:free",
                "deepseek/deepseek-chat-v3-0324:free",
                "openai/gpt-4o",  # paid
            ]
        )
        models = asyncio.run(provider.fetch_models())
        by_id = {m.id: m for m in models}
        assert by_id["meta-llama/llama-3.1-8b-instruct:free"].is_free is True
        assert by_id["deepseek/deepseek-chat-v3-0324:free"].is_free is True
        assert by_id["openai/gpt-4o"].is_free is False

    def test_openrouter_free_fallback_chain_orders_by_priority(self):
        import asyncio

        provider = PROVIDER_OPENROUTER.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                "qwen/qwen3-30b:free",
                "mistralai/mistral-7b-instruct:free",
                "meta-llama/llama-3.1-8b-instruct:free",
            ]
        )
        asyncio.run(provider.fetch_models())
        chain = provider.free_fallback_chain()
        assert all(c.endswith(":free") for c in chain)
        # Priority order: llama, deepseek, nemotron, qwen, mistral
        assert chain.index("meta-llama/llama-3.1-8b-instruct:free") < chain.index(
            "qwen/qwen3-30b:free"
        )
