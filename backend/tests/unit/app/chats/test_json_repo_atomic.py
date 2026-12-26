# -*- coding: utf-8 -*-
"""TDD tests for atomic-write integration in JsonChatRepository (#111).

``JsonChatRepository.save`` must use :func:`yanzhiti.utils.atomic_write`
so a crash mid-write never leaves a half-written ``chats.json`` that
would corrupt the user's chat history on next load.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from yanzhiti.app.chats.models import ChatsFile
from yanzhiti.app.chats.repo.json_repo import JsonChatRepository


def test_save_uses_atomic_write_helper():
    """``save`` source must call ``atomic_write`` (not bare write_text)."""
    src = inspect.getsource(JsonChatRepository.save)
    assert "atomic_write" in src, (
        "JsonChatRepository.save must use atomic_write for crash safety"
    )


@pytest.mark.asyncio
async def test_save_preserves_old_file_on_write_failure(
    tmp_path: Path,
    monkeypatch,
):
    """If atomic_write raises, the pre-existing file must be untouched."""
    repo_path = tmp_path / "chats.json"
    # Seed with an existing valid file.
    old_payload = {"version": 1, "chats": []}
    repo_path.write_text(json.dumps(old_payload), encoding="utf-8")

    repo = JsonChatRepository(repo_path)

    # Force atomic_write to fail on the target path.
    from yanzhiti.utils import atomic as atomic_mod
    from yanzhiti.utils.atomic import AtomicWriteError

    def _boom(path, content, **kw):
        raise AtomicWriteError("simulated disk full")

    monkeypatch.setattr(
        "yanzhiti.app.chats.repo.json_repo.atomic_write", _boom
    )

    with pytest.raises(AtomicWriteError):
        await repo.save(ChatsFile(version=1, chats=[]))

    # Original file must be intact.
    assert json.loads(repo_path.read_text(encoding="utf-8")) == old_payload


@pytest.mark.asyncio
async def test_save_writes_valid_json(tmp_path: Path):
    """Sanity: a successful save produces a readable JSON file."""
    repo_path = tmp_path / "chats.json"
    repo = JsonChatRepository(repo_path)
    await repo.save(ChatsFile(version=1, chats=[]))

    data = json.loads(repo_path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["chats"] == []


@pytest.mark.asyncio
async def test_save_no_tmp_residue(tmp_path: Path):
    """After a successful save, no .tmp.* files must linger."""
    repo_path = tmp_path / "chats.json"
    repo = JsonChatRepository(repo_path)
    await repo.save(ChatsFile(version=1, chats=[]))

    residue = list(tmp_path.glob("*.tmp*"))
    assert residue == [], f"temp files left behind: {residue}"
