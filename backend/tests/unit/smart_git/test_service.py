# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_service.py

SPEC-SVC-01 ~ SPEC-SVC-04 行为规范测试。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiti.smart_git.service import (
    SmartGitService,
    create_provider_call_from_active,
)
from yanzhiti.smart_git.utils.config import SmartGitConfig


@pytest.fixture
def provider_call():
    """A fake provider_call that returns a canned commit message."""
    return MagicMock(return_value="feat: add new module")


@pytest.fixture
def service(provider_call) -> SmartGitService:
    return SmartGitService(
        config=SmartGitConfig(),
        provider_call=provider_call,
    )


# --- SPEC-SVC-01: construction & workspace ---------------------------------


class TestSmartGitServiceConstruction:
    def test_default_config_when_none(self) -> None:
        svc = SmartGitService()
        assert svc.config is not None

    def test_set_workspace_rebuilds_engine(
        self, service: SmartGitService, tmp_path: Path
    ) -> None:
        service.set_workspace(tmp_path)
        assert service._git_engine is not None
        assert service._git_engine.cwd == tmp_path


# --- SPEC-SVC-02: generate_commit_message ---------------------------------


class TestGenerateCommitMessage:
    @pytest.mark.asyncio
    async def test_returns_message_when_diff_present(
        self,
        service: SmartGitService,
        tmp_path: Path,
        provider_call: MagicMock,
    ) -> None:
        service.set_workspace(tmp_path)
        # Patch git engine to return non-empty diff
        service._git_engine.get_staged_diff = AsyncMock(
            return_value="diff --git a/x b/x\n+added"
        )
        msg = await service.generate_commit_message()
        assert msg == "feat: add new module"
        provider_call.assert_called_once()

    @pytest.mark.asyncio
    async def test_returns_empty_when_no_diff(
        self,
        service: SmartGitService,
        tmp_path: Path,
        provider_call: MagicMock,
    ) -> None:
        service.set_workspace(tmp_path)
        service._git_engine.get_staged_diff = AsyncMock(return_value="")
        msg = await service.generate_commit_message()
        assert msg == ""
        provider_call.assert_not_called()

    @pytest.mark.asyncio
    async def test_unstaged_diff_when_staged_false(
        self,
        service: SmartGitService,
        tmp_path: Path,
    ) -> None:
        service.set_workspace(tmp_path)
        service._git_engine.safe_diff = AsyncMock(return_value="unstaged diff")
        msg = await service.generate_commit_message(staged=False)
        assert msg == "feat: add new module"
        service._git_engine.safe_diff.assert_called_once()


# --- SPEC-SVC-03: analyze_conflicts ---------------------------------------


class TestAnalyzeConflicts:
    @pytest.mark.asyncio
    async def test_returns_empty_when_no_conflicts(
        self,
        service: SmartGitService,
        tmp_path: Path,
    ) -> None:
        service.set_workspace(tmp_path)
        service._git_engine.list_conflicted_files = AsyncMock(return_value=[])
        results = await service.analyze_conflicts()
        assert results == []

    @pytest.mark.asyncio
    async def test_returns_results_for_conflicted_files(
        self,
        service: SmartGitService,
        tmp_path: Path,
    ) -> None:
        service.set_workspace(tmp_path)
        service._git_engine.list_conflicted_files = AsyncMock(
            return_value=["a.py"]
        )
        # Patch branch manager
        fake_result = MagicMock()
        fake_result.file_path = "a.py"
        service._branch_manager.resolve_file = AsyncMock(
            return_value=fake_result
        )
        results = await service.analyze_conflicts()
        assert len(results) == 1
        assert results[0].file_path == "a.py"


# --- SPEC-SVC-04: apply_conflict_resolution -------------------------------


class TestApplyConflictResolution:
    @pytest.mark.asyncio
    async def test_delegates_to_branch_manager(
        self,
        service: SmartGitService,
        tmp_path: Path,
    ) -> None:
        service.set_workspace(tmp_path)
        service._branch_manager.apply_resolutions = AsyncMock(
            return_value="resolved content"
        )
        result = await service.apply_conflict_resolution("f.py", ["r1"])
        assert result == "resolved content"
        service._branch_manager.apply_resolutions.assert_called_once_with(
            "f.py", ["r1"]
        )


# --- create_provider_call_from_active: local provider /v1 fix --------------


class TestCreateProviderCallFromActive:
    """Tests for the local provider base_url /v1 normalisation.

    Local providers may store a ``base_url`` without the OpenAI-compatible
    ``/v1`` suffix, but the OpenAI client requires it.
    ``create_provider_call_from_active`` must re-append a single ``/v1``
    suffix when the active provider has ``is_local`` set.
    """

    def test_local_provider_base_url_gets_v1_suffix(self) -> None:
        """A local provider's base_url should have /v1 re-appended."""
        from yanzhiti.providers.openai_provider import OpenAIProvider

        local = OpenAIProvider(
            id="local-llm",
            name="Local LLM",
            base_url="http://localhost:11434",
            api_key="EMPTY",
            is_local=True,
        )

        model_slot = MagicMock()
        model_slot.provider_id = "local-llm"
        model_slot.model = "qwen2.5:7b"

        manager = MagicMock()
        manager.get_active_model.return_value = model_slot
        manager.get_provider.return_value = local

        with patch(
            "yanzhiti.providers.provider_manager.ProviderManager.get_instance",
            return_value=manager,
        ):
            provider_call = create_provider_call_from_active()

        assert provider_call is not None
        # Inspect the closure to verify base_url has /v1 appended.
        # We do this by patching OpenAI to capture the base_url argument.
        captured: dict = {}

        class FakeOpenAI:
            def __init__(self, base_url=None, api_key=None):
                captured["base_url"] = base_url
                captured["api_key"] = api_key

            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        resp = MagicMock()
                        resp.choices[0].message.content = "ok"
                        return resp

        with patch("openai.OpenAI", FakeOpenAI):
            provider_call("system", "user")

        assert captured["base_url"] == "http://localhost:11434/v1"
        assert captured["api_key"] == "EMPTY"

    def test_openai_provider_base_url_unchanged(self) -> None:
        """Non-local providers should keep their base_url as-is."""
        from yanzhiti.providers.openai_provider import OpenAIProvider

        openai_provider = OpenAIProvider(
            id="openai",
            name="OpenAI",
            base_url="https://api.openai.com/v1",
            api_key="sk-test",
        )

        model_slot = MagicMock()
        model_slot.provider_id = "openai"
        model_slot.model = "gpt-4o"

        manager = MagicMock()
        manager.get_active_model.return_value = model_slot
        manager.get_provider.return_value = openai_provider

        with patch(
            "yanzhiti.providers.provider_manager.ProviderManager.get_instance",
            return_value=manager,
        ):
            provider_call = create_provider_call_from_active()

        assert provider_call is not None

        captured: dict = {}

        class FakeOpenAI:
            def __init__(self, base_url=None, api_key=None):
                captured["base_url"] = base_url
                captured["api_key"] = api_key

            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        resp = MagicMock()
                        resp.choices[0].message.content = "ok"
                        return resp

        with patch("openai.OpenAI", FakeOpenAI):
            provider_call("system", "user")

        # OpenAI provider base_url should not be modified
        assert captured["base_url"] == "https://api.openai.com/v1"

    def test_returns_none_when_no_active_model(self) -> None:
        """Should return None when there is no active model."""
        manager = MagicMock()
        manager.get_active_model.return_value = None

        with patch(
            "yanzhiti.providers.provider_manager.ProviderManager.get_instance",
            return_value=manager,
        ):
            result = create_provider_call_from_active()

        assert result is None

    def test_returns_none_when_provider_not_found(self) -> None:
        """Should return None when the provider is not registered."""
        model_slot = MagicMock()
        model_slot.provider_id = "missing"
        model_slot.model = "test"

        manager = MagicMock()
        manager.get_active_model.return_value = model_slot
        manager.get_provider.return_value = None

        with patch(
            "yanzhiti.providers.provider_manager.ProviderManager.get_instance",
            return_value=manager,
        ):
            result = create_provider_call_from_active()

        assert result is None
