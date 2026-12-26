# -*- coding: utf-8 -*-
# pylint: disable=redefined-outer-name,protected-access,unused-argument
"""Tests for BaseMemoryManager abstract base class."""
import asyncio
from unittest.mock import MagicMock

import pytest


# ---------------------------------------------------------------------------
# Concrete subclass for testing the abstract base
# ---------------------------------------------------------------------------


def _make_concrete_class():
    """Return a minimal concrete subclass of BaseMemoryManager."""
    from yanzhiti.agents.memory.base_memory_manager import (
        BaseMemoryManager,
    )

    class ConcreteMemoryManager(BaseMemoryManager):
        async def start(self):
            pass

        async def close(self):
            return True

        def get_memory_prompt(self) -> str:
            return ""

        def list_memory_tools(self):
            return []

        # Compat: older installed versions declare these as abstract too
        async def compact_tool_result(self, **_kwargs):
            pass

        async def check_context(self, **_kwargs):
            return ([], [], True)

        async def compact_memory(self, messages, **_kwargs):
            return ""

        async def summary_memory(self, messages, **_kwargs):
            return ""

        async def memory_search(self, query, **_kwargs):
            return None

        def get_in_memory_memory(self, **_kwargs):
            return None

    return ConcreteMemoryManager


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def manager_class():
    return _make_concrete_class()


@pytest.fixture
def manager(manager_class, tmp_path):
    return manager_class(
        working_dir=str(tmp_path),
        agent_id="test-agent",
    )


# ---------------------------------------------------------------------------
# TestBaseMemoryManagerInit
# ---------------------------------------------------------------------------


class TestBaseMemoryManagerInit:
    """P0: Initialization tests for BaseMemoryManager."""

    def test_working_dir_is_stored(self, manager, tmp_path):
        assert manager.working_dir == str(tmp_path)

    def test_agent_id_is_stored(self, manager):
        assert manager.agent_id == "test-agent"

    def test_summary_task_info_starts_empty(self, manager):
        assert manager._summary_task_info == {}

    def test_task_counter_starts_at_zero(self, manager):
        assert manager._task_counter == 0

    def test_worker_task_is_none_initially(self, manager):
        assert manager._worker_task is None


# ---------------------------------------------------------------------------
# TestBaseMemoryManagerAddSummarizeTask
# ---------------------------------------------------------------------------


class TestBaseMemoryManagerAddSummarizeTask:
    """P1: Tests for add_summarize_task."""

    async def test_adds_task_info_entry(self, manager):
        """Scheduling a task creates an entry in _summary_task_info."""
        msgs = [MagicMock()]
        manager.add_summarize_task(msgs)
        assert len(manager._summary_task_info) == 1
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass

    async def test_task_starts_as_pending(self, manager):
        """New task has status 'pending'."""
        manager.add_summarize_task([MagicMock()])
        info = list(manager._summary_task_info.values())[0]
        assert info["status"] == "pending"
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass

    async def test_counter_increments_per_task(self, manager):
        """Each call increments the task counter."""
        manager.add_summarize_task([MagicMock()])
        manager.add_summarize_task([MagicMock()])
        assert manager._task_counter == 2
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass

    async def test_worker_task_created(self, manager):
        """Scheduling a task starts the background worker."""
        manager.add_summarize_task([MagicMock()])
        assert manager._worker_task is not None
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass


# ---------------------------------------------------------------------------
# TestBaseMemoryManagerListSummarizeStatus
# ---------------------------------------------------------------------------


class TestBaseMemoryManagerListSummarizeStatus:
    """P1: Tests for list_summarize_status."""

    def test_returns_empty_when_no_tasks(self, manager):
        result = manager.list_summarize_status()
        assert result == []

    async def test_returns_status_for_pending_task(self, manager):
        manager.add_summarize_task([MagicMock()])
        statuses = manager.list_summarize_status()
        assert len(statuses) == 1
        assert statuses[0]["status"] == "pending"
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass

    async def test_status_dict_has_required_keys(self, manager):
        manager.add_summarize_task([MagicMock()])
        status = manager.list_summarize_status()[0]
        for key in ("task_id", "start_time", "status", "result", "error"):
            assert key in status
        if manager._worker_task:
            manager._worker_task.cancel()
            try:
                await manager._worker_task
            except (asyncio.CancelledError, Exception):
                pass


# ---------------------------------------------------------------------------
# QwenPaw ReMe reranker parity
# ---------------------------------------------------------------------------


class TestMemoryReranker:
    """P1: Optional post-fusion reranker on search_combined."""

    async def test_no_reranker_by_default(self, manager):
        assert getattr(manager, "_reranker", None) is None

    async def test_set_reranker_installs_callable(self, manager):
        def fake(query, results):
            return results

        manager.set_reranker(fake)
        assert manager._reranker is fake

    async def test_reranker_reorders_fused_results(self, manager):
        calls = {}

        async def fake_search(query, **kwargs):
            return [
                {"memory": "low", "score": 0.9},
                {"memory": "high", "score": 0.1},
            ]

        def fake_reranker(query, results):
            calls["query"] = query
            return list(reversed(results))

        manager.search = fake_search
        manager.set_reranker(fake_reranker)
        out = await manager.search_combined("the query", top_k=3)
        assert calls.get("query") == "the query"
        # reversed -> high score item now first
        assert out[0]["memory"] == "high"

    async def test_reranker_error_falls_back_to_fused_order(self, manager):
        async def fake_search(query, **kwargs):
            return [{"memory": "a", "score": 0.9}]

        def bad_reranker(query, results):
            raise RuntimeError("boom")

        manager.search = fake_search
        manager.set_reranker(bad_reranker)
        out = await manager.search_combined("q", top_k=3)
        assert out[0]["memory"] == "a"

    async def test_rerank_can_be_skipped_via_kwarg(self, manager):
        calls = {"n": 0}

        async def fake_search(query, **kwargs):
            return [{"memory": "a", "score": 0.9}]

        def fake_reranker(query, results):
            calls["n"] += 1
            return results

        manager.search = fake_search
        manager.set_reranker(fake_reranker)
        await manager.search_combined("q", top_k=3, rerank=False)
        assert calls["n"] == 0
