# -*- coding: utf-8 -*-
# pylint: disable=protected-access,redefined-outer-name
"""tests/unit/smart_git/test_integration.py

验证 smart_git 子项目与 git router / CLI 的集成点可正常加载与调用。
"""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from yanzhiti.app.routers import git as git_router
from yanzhiti.smart_git.service import SmartGitService


# --- router 端点可发现 ------------------------------------------------------


class TestRouterEndpointsRegistered:
    def test_ai_commit_endpoint_exists(self) -> None:
        routes = {r.path for r in git_router.router.routes}
        assert "/workspace/git/ai-commit" in routes

    def test_conflicts_endpoint_exists(self) -> None:
        routes = {r.path for r in git_router.router.routes}
        assert "/workspace/git/conflicts" in routes

    def test_resolve_conflict_endpoint_exists(self) -> None:
        routes = {r.path for r in git_router.router.routes}
        assert "/workspace/git/resolve-conflict" in routes


# --- _get_smart_git_service 工厂 -------------------------------------------


class TestGetSmartGitService:
    def test_returns_service_bound_to_cwd(self, tmp_path: Path) -> None:
        fake_request = MagicMock()
        svc = git_router._get_smart_git_service(fake_request, tmp_path)
        assert isinstance(svc, SmartGitService)
        assert svc._git_engine is not None
        assert svc._git_engine.cwd == tmp_path


# --- 端点行为（mock service） -----------------------------------------------


class TestAICommitEndpoint:
    @pytest.mark.asyncio
    async def test_returns_message_on_success(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from fastapi import Request

        # Build a fake request that resolves workspace to tmp_path
        fake_request = MagicMock(spec=Request)
        monkeypatch.setattr(
            git_router,
            "get_agent_for_request",
            AsyncMock(return_value=MagicMock()),
        )
        monkeypatch.setattr(
            git_router, "get_coding_dir", lambda _ws: tmp_path
        )

        fake_svc = MagicMock(spec=SmartGitService)
        fake_svc.generate_commit_message = AsyncMock(
            return_value="feat: add x"
        )
        monkeypatch.setattr(
            git_router,
            "_get_smart_git_service",
            lambda _req, _cwd: fake_svc,
        )

        body = git_router.AICommitRequest(staged=True)
        result = await git_router.ai_commit_message(body, fake_request)
        assert result == {"message": "feat: add x"}

    @pytest.mark.asyncio
    async def test_raises_when_no_diff(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from fastapi import HTTPException, Request

        fake_request = MagicMock(spec=Request)
        monkeypatch.setattr(
            git_router,
            "get_agent_for_request",
            AsyncMock(return_value=MagicMock()),
        )
        monkeypatch.setattr(
            git_router, "get_coding_dir", lambda _ws: tmp_path
        )

        fake_svc = MagicMock(spec=SmartGitService)
        fake_svc.generate_commit_message = AsyncMock(return_value="")
        monkeypatch.setattr(
            git_router,
            "_get_smart_git_service",
            lambda _req, _cwd: fake_svc,
        )

        body = git_router.AICommitRequest(staged=True)
        with pytest.raises(HTTPException) as exc:
            await git_router.ai_commit_message(body, fake_request)
        assert exc.value.status_code == 400


class TestAnalyzeConflictsEndpoint:
    @pytest.mark.asyncio
    async def test_returns_empty_when_no_conflicts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from fastapi import Request

        fake_request = MagicMock(spec=Request)
        monkeypatch.setattr(
            git_router,
            "get_agent_for_request",
            AsyncMock(return_value=MagicMock()),
        )
        monkeypatch.setattr(
            git_router, "get_coding_dir", lambda _ws: tmp_path
        )

        fake_svc = MagicMock(spec=SmartGitService)
        fake_svc.analyze_conflicts = AsyncMock(return_value=[])
        monkeypatch.setattr(
            git_router,
            "_get_smart_git_service",
            lambda _req, _cwd: fake_svc,
        )

        result = await git_router.analyze_conflicts(fake_request)
        assert result.files == []


class TestResolveConflictEndpoint:
    @pytest.mark.asyncio
    async def test_applies_resolution(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from fastapi import Request

        fake_request = MagicMock(spec=Request)
        monkeypatch.setattr(
            git_router,
            "get_agent_for_request",
            AsyncMock(return_value=MagicMock()),
        )
        monkeypatch.setattr(
            git_router, "get_coding_dir", lambda _ws: tmp_path
        )

        fake_svc = MagicMock(spec=SmartGitService)
        fake_svc.apply_conflict_resolution = AsyncMock(
            return_value="resolved content"
        )
        monkeypatch.setattr(
            git_router,
            "_get_smart_git_service",
            lambda _req, _cwd: fake_svc,
        )

        body = git_router.ResolveConflictRequest(
            file_path="a.py", resolutions=["merged"]
        )
        result = await git_router.resolve_conflict(body, fake_request)
        assert result["file_path"] == "a.py"
        assert result["content"] == "resolved content"


# --- CLI 命令可加载 ---------------------------------------------------------


class TestCLICommandRegistered:
    def test_sgc_command_loadable(self) -> None:
        from yanzhiti.cli.smart_git_cmd import sgc_group

        assert sgc_group.name == "sgc"
        sub_commands = set(sgc_group.commands.keys())
        assert "commit" in sub_commands
        assert "resolve" in sub_commands

    def test_sgc_registered_in_main_cli(self) -> None:
        from yanzhiti.cli.main import cli

        assert "sgc" in cli.lazy_subcommands
