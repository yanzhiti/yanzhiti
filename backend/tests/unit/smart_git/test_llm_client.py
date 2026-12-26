# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_llm_client.py

SPEC-LLM-01 ~ SPEC-LLM-04 行为规范测试。
"""
from __future__ import annotations

from typing import Callable

import pytest

from yanzhiti.smart_git.core.llm_client import LLMClient
from yanzhiti.smart_git.exceptions import SmartGitError
from yanzhiti.smart_git.utils.config import SmartGitConfig


# --- SPEC-LLM-01: init ----------------------------------------------------


class TestLLMClientInit:
    def test_init_stores_config_without_network(self) -> None:
        cfg = SmartGitConfig()
        client = LLMClient(cfg)
        assert client.config is cfg

    def test_init_accepts_provider_call(self) -> None:
        def cb(system: str, user: str) -> str:
            return "ok"

        client = LLMClient(SmartGitConfig(), provider_call=cb)
        assert client._provider_call is cb


# --- SPEC-LLM-04: provider_call injection ---------------------------------


class TestProviderCallInjection:
    def test_chat_uses_provider_call(self) -> None:
        calls: list[tuple[str, str]] = []

        def cb(system: str, user: str) -> str:
            calls.append((system, user))
            return "generated"

        client = LLMClient(SmartGitConfig(), provider_call=cb)
        result = client.chat("sys", "usr")
        assert result == "generated"
        assert calls == [("sys", "usr")]

    def test_stream_chat_uses_provider_call_single_yield(self) -> None:
        def cb(system: str, user: str) -> str:
            return "chunk"

        client = LLMClient(SmartGitConfig(), provider_call=cb)
        chunks = list(client.stream_chat("sys", "usr"))
        assert chunks == ["chunk"]


# --- SPEC-LLM-02: chat without config -------------------------------------


class TestChatWithoutConfig:
    def test_raises_when_not_configured_and_no_provider(self) -> None:
        client = LLMClient(SmartGitConfig())
        with pytest.raises(SmartGitError) as exc:
            client.chat("sys", "usr")
        assert "not configured" in exc.value.message.lower()

    def test_raises_when_only_api_base_set(self) -> None:
        cfg = SmartGitConfig(api_base="https://x", api_key="")
        client = LLMClient(cfg)
        with pytest.raises(SmartGitError):
            client.chat("sys", "usr")


# --- SPEC-LLM-02: retry mechanism -----------------------------------------


class TestRetryMechanism:
    def test_retries_on_failure_then_succeeds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        attempts = {"n": 0}

        def flaky(system: str, user: str) -> str:
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise ConnectionError("transient")
            return "ok"

        # Patch sleep to avoid real delays
        from yanzhiti.smart_git.core import llm_client as lc_mod

        monkeypatch.setattr(lc_mod.time, "sleep", lambda _s: None)

        client = LLMClient(SmartGitConfig(), provider_call=flaky)
        result = client.chat("sys", "usr")
        assert result == "ok"
        assert attempts["n"] == 3

    def test_raises_after_max_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def always_fail(system: str, user: str) -> str:
            raise ConnectionError("down")

        from yanzhiti.smart_git.core import llm_client as lc_mod

        monkeypatch.setattr(lc_mod.time, "sleep", lambda _s: None)

        client = LLMClient(SmartGitConfig(), provider_call=always_fail)
        with pytest.raises(ConnectionError):
            client.chat("sys", "usr")


# --- SPEC-LLM-03: stream_chat fallback ------------------------------------


class TestStreamChatFallback:
    def test_fallback_single_yield_when_not_configured(self) -> None:
        # With provider_call provided, stream_chat should yield once
        def cb(system: str, user: str) -> str:
            return "full response"

        client = LLMClient(SmartGitConfig(), provider_call=cb)
        chunks = list(client.stream_chat("sys", "usr"))
        assert chunks == ["full response"]

    def test_stream_chat_without_config_raises(self) -> None:
        client = LLMClient(SmartGitConfig())
        with pytest.raises(SmartGitError):
            list(client.stream_chat("sys", "usr"))
