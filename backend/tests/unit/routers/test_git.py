# -*- coding: utf-8 -*-
# pylint: disable=protected-access
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from yanzhiti.app.routers import git as git_router
from yanzhiti.utils.command_runner import CommandResult


@pytest.mark.asyncio
async def test_git_helper_uses_shared_command_runner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    recorded: dict[str, Any] = {}

    async def fake_run_command_async(command, **kwargs):
        recorded["command"] = list(command)
        recorded["kwargs"] = kwargs
        return CommandResult(
            command=list(command),
            returncode=0,
            stdout="ok",
            stderr="",
        )

    monkeypatch.setattr(
        git_router,
        "run_command_async",
        fake_run_command_async,
    )

    rc, out, err = await git_router._git(tmp_path, "status")

    assert (rc, out, err) == (0, "ok", "")
    assert recorded["command"] == ["git", "status"]
    assert recorded["kwargs"] == {
        "cwd": str(tmp_path),
        "encoding": "utf-8",
        "errors": "replace",
        "check": False,
        "timeout": None,
    }


# ---------------------------------------------------------------------------
# Tests for push / pull / fetch / merge / stash / stash-pop / remotes / add
# These endpoints were missing on the backend but called by the Smart Git
# frontend (console/src/api/modules/git.ts). They are simple wrappers around
# the corresponding git subcommands.
# ---------------------------------------------------------------------------


def _install_git_stub(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    stdout: str = "",
    stderr: str = "",
    returncode: int = 0,
) -> dict[str, Any]:
    """Replace ``_git`` so we can capture the args it was called with.

    Also patches ``get_agent_for_request``/``get_coding_dir`` so endpoints
    can be invoked without a real Request.
    """
    recorded: dict[str, Any] = {"calls": []}

    async def fake_git(cwd: Path, *args: str) -> tuple[int, str, str]:
        recorded["calls"].append({"cwd": cwd, "args": list(args)})
        return returncode, stdout, stderr

    async def fake_get_agent(request):  # noqa: ANN001
        return "fake-workspace"

    def fake_get_coding_dir(workspace):  # noqa: ANN001
        return tmp_path

    monkeypatch.setattr(git_router, "_git", fake_git)
    monkeypatch.setattr(
        git_router, "get_agent_for_request", fake_get_agent
    )
    monkeypatch.setattr(git_router, "get_coding_dir", fake_get_coding_dir)
    return recorded


@pytest.mark.asyncio
async def test_push_invokes_git_push_with_remote_and_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(
        monkeypatch, tmp_path, stdout="Everything up-to-date"
    )
    body = git_router.PushRequest(remote="origin", branch="main")
    result = await git_router.push(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "Everything up-to-date"}
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["push", "origin", "main"]}]


@pytest.mark.asyncio
async def test_push_without_args_invokes_bare_push(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="ok")
    body = git_router.PushRequest()
    await git_router.push(body, request=None)  # type: ignore[arg-type]
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["push"]}]


@pytest.mark.asyncio
async def test_push_failure_raises_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_git_stub(
        monkeypatch,
        tmp_path,
        stderr="Permission denied",
        returncode=1,
    )
    body = git_router.PushRequest(remote="origin")
    with pytest.raises(git_router.HTTPException) as exc:
        await git_router.push(body, request=None)  # type: ignore[arg-type]
    assert exc.value.status_code == 400
    assert "Permission denied" in exc.value.detail


@pytest.mark.asyncio
async def test_pull_invokes_git_pull(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="Already up to date")
    body = git_router.PullRequest(remote="origin", branch="main")
    result = await git_router.pull(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "Already up to date"}
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["pull", "origin", "main"]}]


@pytest.mark.asyncio
async def test_fetch_invokes_git_fetch_with_remote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="fetched")
    body = git_router.FetchRequest(remote="origin")
    result = await git_router.fetch(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "fetched"}
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["fetch", "origin"]}]


@pytest.mark.asyncio
async def test_fetch_without_remote_invokes_bare_fetch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path)
    body = git_router.FetchRequest()
    await git_router.fetch(body, request=None)  # type: ignore[arg-type]
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["fetch"]}]


@pytest.mark.asyncio
async def test_merge_invokes_git_merge_with_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="merged")
    body = git_router.MergeRequest(branch="feature-1")
    result = await git_router.merge(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "merged"}
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["merge", "feature-1"]}]


@pytest.mark.asyncio
async def test_merge_conflict_raises_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_git_stub(
        monkeypatch,
        tmp_path,
        stderr="Merge conflict",
        returncode=1,
    )
    body = git_router.MergeRequest(branch="bad")
    with pytest.raises(git_router.HTTPException) as exc:
        await git_router.merge(body, request=None)  # type: ignore[arg-type]
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_stash_invokes_git_stash_push_with_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="Saved working directory")
    body = git_router.StashRequest(message="wip")
    result = await git_router.stash(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "Saved working directory"}
    assert recorded["calls"] == [
        {"cwd": tmp_path, "args": ["stash", "push", "-m", "wip"]}
    ]


@pytest.mark.asyncio
async def test_stash_without_message_uses_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path)
    body = git_router.StashRequest()
    await git_router.stash(body, request=None)  # type: ignore[arg-type]
    # Without a message, just `git stash push` (no -m flag)
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["stash", "push"]}]


@pytest.mark.asyncio
async def test_stash_pop_invokes_git_stash_pop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="restored")
    body = git_router.StashPopRequest()
    result = await git_router.stash_pop(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "restored"}
    assert recorded["calls"] == [{"cwd": tmp_path, "args": ["stash", "pop"]}]


@pytest.mark.asyncio
async def test_stash_pop_with_index_uses_stash_ref(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path)
    body = git_router.StashPopRequest(index=2)
    await git_router.stash_pop(body, request=None)  # type: ignore[arg-type]
    assert recorded["calls"] == [
        {"cwd": tmp_path, "args": ["stash", "pop", "stash@{2}"]}
    ]


@pytest.mark.asyncio
async def test_list_remotes_parses_git_remote_v(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # ``git remote -v`` output format: "<name>\t<url> (<type>)"
    remote_output = (
        "origin\thttps://example.com/repo.git (fetch)\n"
        "origin\thttps://example.com/repo.git (push)\n"
        "upstream\thttps://example.com/up.git (fetch)\n"
        "upstream\thttps://example.com/up.git (push)\n"
    )
    _install_git_stub(monkeypatch, tmp_path, stdout=remote_output)
    result = await git_router.list_remotes(request=None)  # type: ignore[arg-type]
    # Each remote appears once (fetch+push collapsed)
    names = [r["name"] for r in result["remotes"]]
    assert names == ["origin", "upstream"]
    origin = result["remotes"][0]
    assert origin["url"] == "https://example.com/repo.git"
    assert origin["type"] == "fetch"


@pytest.mark.asyncio
async def test_list_remotes_returns_empty_when_no_remote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_git_stub(monkeypatch, tmp_path, stdout="")
    result = await git_router.list_remotes(request=None)  # type: ignore[arg-type]
    assert result == {"remotes": []}


@pytest.mark.asyncio
async def test_add_remote_invokes_git_remote_add(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded = _install_git_stub(monkeypatch, tmp_path, stdout="added")
    body = git_router.AddRemoteRequest(name="origin", url="https://example.com/r.git")
    result = await git_router.add_remote(body, request=None)  # type: ignore[arg-type]
    assert result == {"output": "added"}
    assert recorded["calls"] == [
        {"cwd": tmp_path, "args": ["remote", "add", "origin", "https://example.com/r.git"]}
    ]


@pytest.mark.asyncio
async def test_add_remote_failure_raises_400(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_git_stub(
        monkeypatch,
        tmp_path,
        stderr="remote origin already exists",
        returncode=1,
    )
    body = git_router.AddRemoteRequest(name="origin", url="https://x.git")
    with pytest.raises(git_router.HTTPException) as exc:
        await git_router.add_remote(body, request=None)  # type: ignore[arg-type]
    assert exc.value.status_code == 400
