# -*- coding: utf-8 -*-
"""Test cases for free providers: LLM7.io."""

import pytest

from yanzhiti.providers.provider_manager import (
    PROVIDER_LLM7,
)
from yanzhiti.providers.openai_provider import OpenAIProvider


class TestLLM7Provider:
    """Tests for LLM7.io provider configuration."""

    def test_provider_config(self):
        """Test LLM7 provider basic configuration."""
        assert PROVIDER_LLM7.id == "llm7"
        assert PROVIDER_LLM7.name == "LLM7.io"
        assert PROVIDER_LLM7.base_url == "https://api.llm7.io/v1"
        assert PROVIDER_LLM7.api_key_prefix == ""
        assert PROVIDER_LLM7.require_api_key == False
        assert PROVIDER_LLM7.freeze_url == True
        assert PROVIDER_LLM7.meta.get("is_free_tier") == True

    def test_models_count(self):
        """Test LLM7 has 2 free routing models."""
        assert len(PROVIDER_LLM7.models) == 2

    def test_models_list(self):
        """Test LLM7 model IDs (routing models, not specific model names)."""
        model_ids = [m.id for m in PROVIDER_LLM7.models]
        expected_ids = [
            "default",
            "fast",
        ]
        for expected_id in expected_ids:
            assert expected_id in model_ids, f"Missing model: {expected_id}"

    def test_all_models_marked_free(self):
        """Test all LLM7 models are marked as free."""
        for model in PROVIDER_LLM7.models:
            assert model.is_free == True, f"{model.id} should be free"


class TestAnonymousAPIKeyHandling:
    """Tests for API key handling when require_api_key=False."""

    def test_anonymous_provider_uses_placeholder(self):
        """Test that empty API key uses empty string for anonymous providers."""
        provider = OpenAIProvider(
            id="test-free",
            name="Test Free Provider",
            base_url="https://api.example.com/v1",
            api_key="",
            require_api_key=False,
        )

        # _client() should use empty string for anonymous access
        client = provider._client()
        assert client.api_key == ""  # Empty string for anonymous access

    def test_regular_provider_uses_actual_key(self):
        """Test that regular providers use the actual API key."""
        provider = OpenAIProvider(
            id="test-paid",
            name="Test Paid Provider",
            base_url="https://api.example.com/v1",
            api_key="sk-test-key",
            require_api_key=True,
        )

        client = provider._client()
        assert client.api_key == "sk-test-key"

    def test_anonymous_provider_with_empty_key_in_credential(self):
        """Test that get_chat_model_instance uses empty string for anonymous providers."""
        provider = OpenAIProvider(
            id="test-free",
            name="Test Free Provider",
            base_url="https://api.example.com/v1",
            api_key="",
            require_api_key=False,
        )

        model = provider.get_chat_model_instance("test-model")

        # The credential should have empty string as API key
        # SecretStr requires get_secret_value() for comparison
        assert model.credential.api_key.get_secret_value() == ""  # Empty string

    def test_regular_provider_with_actual_key_in_credential(self):
        """Test that get_chat_model_instance uses actual key for regular providers."""
        provider = OpenAIProvider(
            id="test-paid",
            name="Test Paid Provider",
            base_url="https://api.example.com/v1",
            api_key="sk-test-key",
            require_api_key=True,
        )

        model = provider.get_chat_model_instance("test-model")
        # SecretStr requires get_secret_value() for comparison
        assert model.credential.api_key.get_secret_value() == "sk-test-key"


class TestPickProbeModel:
    """Tests for _pick_probe_model used to force real chat probes on free providers."""

    def _make_provider(self, models=(), extra_models=()):
        from yanzhiti.providers.openai_provider import OpenAIProvider

        return OpenAIProvider(
            id="test-free",
            name="Test Free Provider",
            base_url="https://api.example.com/v1",
            api_key="",
            require_api_key=False,
            models=list(models),
            extra_models=list(extra_models),
        )

    def _probe(self, provider):
        from yanzhiti.app.routers.providers import _pick_probe_model

        return _pick_probe_model(provider)

    def test_picks_first_known_model(self):
        from yanzhiti.providers.provider import ModelInfo

        provider = self._make_provider(
            models=[
                ModelInfo(id="openai", name="pollinations openai"),
                ModelInfo(id="mistral", name="pollinations mistral"),
            ]
        )
        assert self._probe(provider) == "openai"

    def test_falls_back_to_extra_models(self):
        from yanzhiti.providers.provider import ModelInfo

        provider = self._make_provider(
            extra_models=[ModelInfo(id="gpt-4o", name="gpt-4o")]
        )
        assert self._probe(provider) == "gpt-4o"

    def test_prefers_known_over_extra(self):
        from yanzhiti.providers.provider import ModelInfo

        provider = self._make_provider(
            models=[ModelInfo(id="llama", name="llama")],
            extra_models=[ModelInfo(id="custom", name="custom")],
        )
        assert self._probe(provider) == "llama"

    def test_returns_none_when_no_models(self):
        assert self._probe(self._make_provider()) is None

    def test_skips_blank_ids(self):
        from yanzhiti.providers.provider import ModelInfo

        provider = self._make_provider(
            models=[
                ModelInfo(id="  ", name="blank"),
                ModelInfo(id="gemini", name="pollinations gemini"),
            ]
        )
        assert self._probe(provider) == "gemini"