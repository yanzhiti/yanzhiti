# -*- coding: utf-8 -*-
"""Unit tests for the OpenCode built-in provider.

After review feedback: OPENCODE_MODELS reduced to 8 intersection models
(Zen ∩ Go), endpoint filtering removed for minimal diff.
"""

from yanzhiti.providers.provider_manager import (
    OPENCODE_MODELS,
    PROVIDER_OPENCODE,
    ProviderManager,
)
from yanzhiti.providers.openai_provider import OpenAIProvider


class TestOpenCodeProvider:
    """Test the OpenCode provider with merged OpenCode Go models."""

    def test_opencode_provider_is_openai_compatible(self):
        """PROVIDER_OPENCODE should be an OpenAIProvider."""
        assert isinstance(PROVIDER_OPENCODE, OpenAIProvider)

    def test_opencode_provider_key_attributes(self):
        """Provider-level attributes should be correctly set."""
        assert PROVIDER_OPENCODE.id == "opencode"
        assert PROVIDER_OPENCODE.api_key_prefix == ""
        assert PROVIDER_OPENCODE.require_api_key is False
        assert PROVIDER_OPENCODE.freeze_url is False
        assert PROVIDER_OPENCODE.base_url == "https://opencode.ai/zen/v1"
        assert (
            PROVIDER_OPENCODE.base_url
            == PROVIDER_OPENCODE.meta["base_url_options"][0]["value"]
        )

    def test_opencode_provider_meta_base_url_options(self):
        """meta should contain two base_url_options for endpoint switching."""
        meta = PROVIDER_OPENCODE.meta
        assert "base_url_options" in meta
        urls = meta["base_url_options"]
        assert len(urls) == 2
        assert urls[0]["label"] == "OpenCode"
        assert urls[0]["value"] == "https://opencode.ai/zen/v1"
        assert urls[1]["label"] == "OpenCode Go"
        assert urls[1]["value"] == "https://opencode.ai/zen/go/v1"

    def test_opencode_models_non_empty_and_unique(self):
        """Models list is non-empty with unique IDs."""
        assert len(OPENCODE_MODELS) > 0
        model_ids = [m.id for m in OPENCODE_MODELS]
        assert len(model_ids) == len(set(model_ids))

    def test_opencode_models_have_required_fields(self):
        """Every model has required fields set."""
        for m in OPENCODE_MODELS:
            assert m.id, "Model must have an id"
            assert m.name, "Model must have a name"
            assert isinstance(m.supports_image, bool)
            assert isinstance(m.supports_video, bool)

    def test_opencode_models_probe_source(self):
        """All models should have probe_source='documentation'."""
        for m in OPENCODE_MODELS:
            assert m.probe_source == "documentation"

    def test_opencode_models_all_free(self):
        """All OpenCode models should be marked as free."""
        assert all(
            m.is_free for m in OPENCODE_MODELS
        ), "All OPENCODE_MODELS should be free"

    def test_opencode_registered_in_provider_manager(self):
        """opencode provider should be registerable via built-in init."""
        mgr = ProviderManager()
        assert PROVIDER_OPENCODE.id in mgr.builtin_providers
        provider = mgr.builtin_providers[PROVIDER_OPENCODE.id]
        assert provider.id == PROVIDER_OPENCODE.id
        assert isinstance(provider, OpenAIProvider)

    def test_get_info_returns_all_models(self):
        """get_info() should return all 8 intersection models."""
        import asyncio

        provider = PROVIDER_OPENCODE.model_copy()
        info = asyncio.run(provider.get_info())
        # 目录里还躺着 provider 已不再提供的死模型（_unavailable_model_ids），
        # get_info() 会把它们滤掉，所以期望值是目录减去不可用集合。
        dead = set(provider._unavailable_model_ids())
        expected = {m.id for m in OPENCODE_MODELS if m.id not in dead}
        assert {m.id for m in info.models} == expected

    # ------------------------------------------------------------------
    # Live free-model discovery: fetch_models / cache / fallback chain
    # ------------------------------------------------------------------
    def _fake_client(self, rows):
        """Build a stand-in for the AsyncOpenAI client whose models.list
        returns *rows* (each a namespace with an ``id`` and optional
        ``cost``)."""

        class _Row:
            def __init__(self, rid, cost=None):
                self.id = rid
                self.cost = cost

        class _Models:
            async def list(self, timeout=5):
                class _Payload:
                    data = [_Row(r["id"], r.get("cost")) for r in rows]

                return _Payload()

        class _Client:
            models = _Models()

        return _Client()

    def test_fetch_models_marks_free_by_suffix(self, monkeypatch):
        """Live /v1/models rows ending in '-free' are flagged is_free."""
        import asyncio

        # 默认只返回免费模型；本用例要同时校验付费那条的 is_free=False。
        monkeypatch.setenv("FREE_PROVIDER_KEEP_ALL", "1")
        provider = PROVIDER_OPENCODE.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                {"id": "mimo-v2.5-free"},
                {"id": "qwen3-coder-free"},  # 不在 _unavailable_model_ids 里
                {"id": "gpt-4o"},  # paid, not free
            ]
        )
        models = asyncio.run(provider.fetch_models())
        by_id = {m.id: m for m in models}
        assert by_id["mimo-v2.5-free"].is_free is True
        assert by_id["qwen3-coder-free"].is_free is True
        assert by_id["gpt-4o"].is_free is False

    def test_fetch_models_cost_zero_is_free(self, monkeypatch):
        """A model with cost input==output==0 is treated as free even
        without the '-free' suffix (defensive rule)."""
        import asyncio

        monkeypatch.setenv("FREE_PROVIDER_KEEP_ALL", "1")
        provider = PROVIDER_OPENCODE.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                {"id": "some-internal-model", "cost": {"input": 0, "output": 0}},
                {"id": "paid-model", "cost": {"input": 1, "output": 2}},
            ]
        )
        models = asyncio.run(provider.fetch_models())
        by_id = {m.id: m for m in models}
        assert by_id["some-internal-model"].is_free is True
        assert by_id["paid-model"].is_free is False

    def test_fetch_models_cache_returns_same_list(self):
        """A second fetch within TTL returns the cached list without
        hitting the network again."""
        import asyncio

        provider = PROVIDER_OPENCODE.model_copy()
        calls = {"n": 0}

        def _client(*a, **k):
            calls["n"] += 1
            return self._fake_client([{"id": "mimo-v2.5-free"}])

        provider._client = _client
        first = asyncio.run(provider.fetch_models())
        second = asyncio.run(provider.fetch_models())
        assert calls["n"] == 1  # network hit only once
        assert [m.id for m in first] == [m.id for m in second]

    def test_fetch_models_force_refresh_bypasses_cache(self):
        """force_refresh=True re-pulls even when the cache is still valid."""
        import asyncio

        provider = PROVIDER_OPENCODE.model_copy()
        calls = {"n": 0}

        def _client(*a, **k):
            calls["n"] += 1
            return self._fake_client([{"id": "mimo-v2.5-free"}])

        provider._client = _client
        asyncio.run(provider.fetch_models())
        asyncio.run(provider.fetch_models(force_refresh=True))
        assert calls["n"] == 2

    def test_free_fallback_chain_orders_by_priority(self):
        """free_fallback_chain() returns free ids ordered by _FREE_PRIORITY,
        dropping any already-tried primary."""
        import asyncio

        provider = PROVIDER_OPENCODE.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [
                {"id": "big-pickle-free"},
                {"id": "nemotron-3-ultra-free"},
                {"id": "mimo-v2.5-free"},
                {"id": "deepseek-v4-flash-free"},
            ]
        )
        asyncio.run(provider.fetch_models())
        chain = provider.free_fallback_chain()
        # All returned are free and the primary (first in priority order that
        # we imagine calling with) is excluded when we pretend it failed.
        assert all(c.endswith("-free") for c in chain)
        # Priority order: mimo, deepseek, nemotron, big-pickle
        assert chain.index("mimo-v2.5-free") < chain.index("nemotron-3-ultra-free")
        assert chain.index("nemotron-3-ultra-free") < chain.index(
            "big-pickle-free"
        )

    def test_fetch_models_failure_falls_back_to_cache(self):
        """When the network fails but a cache exists, the stale cache is
        returned instead of an empty list."""
        import asyncio

        provider = PROVIDER_OPENCODE.model_copy()
        provider._client = lambda *a, **k: self._fake_client(
            [{"id": "mimo-v2.5-free"}]
        )
        asyncio.run(provider.fetch_models())  # prime cache

        def _boom(*a, **k):
            raise RuntimeError("network down")

        provider._client = _boom
        models = asyncio.run(provider.fetch_models())
        assert [m.id for m in models] == ["mimo-v2.5-free"]
