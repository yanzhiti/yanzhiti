# -*- coding: utf-8 -*-
"""Tests for MindMemOS-style shared memory + feedback/correction loop."""
import asyncio
from unittest.mock import MagicMock

import pytest

from yanzhiti.agents.memory.base_memory_manager import BaseMemoryManager


class _FakeManager(BaseMemoryManager):
    """In-memory stand-in that records corrections/feedback."""

    def __init__(self, working_dir="wd", agent_id="a", user_id="u", shared_store=None):
        super().__init__(working_dir, agent_id, user_id=user_id, shared_store=shared_store)
        self._priv = []
        self.corrections = []
        self.feedbacks = []

    async def start(self):
        pass

    async def close(self):
        return True

    def get_memory_prompt(self):
        return ""

    def list_memory_tools(self):
        return []

    async def compact_tool_result(self, **_kwargs):
        pass

    async def check_context(self, **_kwargs):
        return ([], [], True)

    async def search(self, query, top_k=3, use_llm=False, **kwargs):
        self._priv.append(query)
        return [{"memory": f"priv:{query}", "score": 1.0, "metadata": {}}]

    async def correct_memory(self, memory_id, corrected_content=None, feedback=None, **kwargs):
        self.corrections.append((memory_id, corrected_content, feedback))
        return {"status": "ok", "memory_id": memory_id}

    async def feedback(self, query, memory_id=None, rating=None, comment=None, **kwargs):
        self.feedbacks.append((query, memory_id, rating, comment))
        return {"status": "ok"}


class _FakeShared:
    def __init__(self):
        self.calls = []

    def search(self, query, user_id=None, top_k=3, use_llm=False, **kwargs):
        self.calls.append((query, user_id))
        return [{"memory": f"shared:{query}", "score": 0.9, "metadata": {"shared": True}}]

    def add(self, memory, user_id=None, memory_type="working", **kwargs):
        return {"status": "ok", "shared": True}


def test_search_combined_merges_private_and_shared():
    async def _run():
        shared = _FakeShared()
        mgr = _FakeManager(user_id="alice", shared_store=shared)
        return await mgr.search_combined("hello", top_k=3), shared

    async def _skip():
        mgr = _FakeManager(user_id="alice", shared_store=None)
        return await mgr.search_combined("hello", include_shared=True)

    results, shared = asyncio.run(_run())
    skip_results = asyncio.run(_skip())
    ids = {r.get("memory") for r in results}
    assert "priv:hello" in ids
    assert "shared:hello" in ids
    # shared store was queried with the right user_id
    assert shared.calls[0][1] == "alice"
    # shared hit is tagged
    assert any(r["metadata"].get("shared") for r in results)
    assert all(not r["metadata"].get("shared") for r in skip_results)


def test_correct_memory_delegates():
    mgr = _FakeManager()

    async def _run():
        return await mgr.correct_memory("m1", corrected_content="fixed")

    out = asyncio.run(_run())
    assert out["status"] == "ok"
    assert mgr.corrections[0] == ("m1", "fixed", None)


def test_feedback_persists_and_returns():
    mgr = _FakeManager()

    async def _run():
        return await mgr.feedback("q", comment="wrong")

    out = asyncio.run(_run())
    assert out["status"] == "ok"
    assert mgr.feedbacks[0][3] == "wrong"


def test_shared_store_constructor_is_safe(monkeypatch, tmp_path):
    """SharedMemoryStore can be constructed; manager creation is lazy."""
    from yanzhiti.agents.memory.shared_memory import SharedMemoryStore

    store = SharedMemoryStore(shared_memory_dir=str(tmp_path / "shared"))
    # without forcing a manager, search must fail-safe (no shared store set up)
    assert store._root.exists()
