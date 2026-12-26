# -*- coding: utf-8 -*-
"""Tests for OpenViking-inspired layered memory system.

Tests the LayeredMemoryStore, L0/L1 heuristic summarizers, and the
BaseMemoryManager integration (search_combined with layered + retrieval_path).
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

import pytest

from yanzhiti.agents.memory.layered_store import (
    LayeredMemoryStore,
    LayeredEntry,
    L0_FILENAME,
    L1_FILENAME,
    L2_FILENAME,
    _heuristic_l0,
    _heuristic_l1,
)


# ---------------------------------------------------------------------------
# Test fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_memory_dir():
    with tempfile.TemporaryDirectory(prefix="test_layered_") as d:
        yield d


@pytest.fixture
def sample_content():
    return """\
# Project Alpha Meeting Notes

## Date: 2026-08-23

## Attendees
- Alice (PM)
- Bob (Engineer)
- Carol (Designer)

## Discussion Points

### Architecture Decision
We decided to use a microservices architecture with the following components:
- API Gateway (Kong)
- Service Mesh (Istio)
- Database: PostgreSQL with read replicas

### Action Items
- Bob to set up CI/CD pipeline by Friday
- Carol to deliver mockups by Wednesday
- Alice to send stakeholder update email

### Risk Assessment
- High risk: database migration from monolith
- Medium risk: team ramp-up on Istio
- Low risk: API Gateway configuration

## Next Meeting
Scheduled for 2026-08-30 at 10:00 AM.
"""


@pytest.fixture
def short_content():
    return "This is a short note about the user's preference for dark mode."


# ---------------------------------------------------------------------------
# Heuristic summarizer tests
# ---------------------------------------------------------------------------

class TestHeuristicSummarizers:
    """Test the zero-dependency heuristic L0/L1 extractors."""

    def test_l0_extracts_heading(self, sample_content):
        """L0 should extract the first heading as summary."""
        l0 = _heuristic_l0(sample_content)
        assert "Project Alpha Meeting Notes" in l0
        assert len(l0) <= 350  # L0_MAX_CHARS

    def test_l0_short_content(self, short_content):
        """L0 should handle short content gracefully."""
        l0 = _heuristic_l0(short_content)
        assert "dark mode" in l0
        assert len(l0) <= 350

    def test_l0_empty_content(self):
        """L0 should handle empty content."""
        assert _heuristic_l0("") == "(empty)"
        assert _heuristic_l0("   ") == "(empty)"

    def test_l1_extracts_headings_and_bullets(self, sample_content):
        """L1 should include headings and bullet points."""
        l1 = _heuristic_l1(sample_content)
        assert "Architecture Decision" in l1
        assert "microservices" in l1
        assert "CI/CD" in l1
        assert len(l1) <= 7000  # L1_MAX_CHARS

    def test_l1_empty_content(self):
        """L1 should handle empty content."""
        assert _heuristic_l1("") == "(empty)"

    def test_l1_with_frontmatter(self):
        """L1 should skip frontmatter."""
        content = """\
---
title: Test
tags: [a, b]
---

# Real Heading

Some content here.
"""
        l1 = _heuristic_l1(content)
        assert "Real Heading" in l1
        assert "title: Test" not in l1


# ---------------------------------------------------------------------------
# LayeredMemoryStore tests
# ---------------------------------------------------------------------------

class TestLayeredMemoryStore:
    """Test the core LayeredMemoryStore functionality."""

    def test_ingest_creates_layers(self, tmp_memory_dir, sample_content):
        """Ingesting a file should create L0, L1, L2 files on disk."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")

        entry = store.ingest(str(source), topic="meeting_notes")

        assert entry is not None
        assert entry.l0 != ""
        assert entry.l1 != ""
        assert entry.l2_loaded is True

        # Check files on disk
        topic_dir = Path(tmp_memory_dir) / "meeting_notes"
        assert (topic_dir / L0_FILENAME).exists()
        assert (topic_dir / L1_FILENAME).exists()
        assert (topic_dir / L2_FILENAME).exists()

    def test_ingest_dedup_by_hash(self, tmp_memory_dir, sample_content):
        """Re-ingesting unchanged content should not regenerate layers."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")

        entry1 = store.ingest(str(source), topic="test")
        original_l0 = entry1.l0
        original_updated = entry1.updated_at

        # Ingest again with same content
        entry2 = store.ingest(str(source), topic="test")
        assert entry2.l0 == original_l0  # unchanged

    def test_get_l0_l1_l2(self, tmp_memory_dir, sample_content):
        """get_l0/l1/l2 should return the correct layer content."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")

        store.ingest(str(source), topic="meeting")

        l0 = store.get_l0("meeting")
        assert l0 is not None
        assert "Project Alpha" in l0 or "Meeting" in l0

        l1 = store.get_l1("meeting")
        assert l1 is not None
        assert "Architecture" in l1

        l2 = store.get_l2("meeting")
        assert l2 is not None
        assert "microservices" in l2

    def test_list_topics(self, tmp_memory_dir, sample_content):
        """list_topics should return all topics with L0 summaries."""
        store = LayeredMemoryStore(tmp_memory_dir)

        for i in range(3):
            source = Path(tmp_memory_dir) / f"source_{i}.md"
            source.write_text(f"# Topic {i}\n\nContent {i}", encoding="utf-8")
            store.ingest(str(source), topic=f"topic_{i}")

        topics = store.list_topics()
        assert len(topics) == 3
        for t in topics:
            assert "topic" in t["topic"]
            assert t["l0"] != ""

    def test_search_l0(self, tmp_memory_dir, sample_content):
        """search should find relevant topics by L0 content."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "meeting.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="meeting")

        results = store.search("meeting project")
        assert len(results) > 0
        assert results[0]["topic"] == "meeting"

    def test_expand_l0_to_l1(self, tmp_memory_dir, sample_content):
        """expand should return deeper layer content."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="test")

        result = store.expand("test", to_layer="l1")
        assert result["expanded"] is True
        assert "Architecture" in result["content"]

    def test_expand_l1_to_l2(self, tmp_memory_dir, sample_content):
        """expand to L2 should return full content."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="test")

        result = store.expand("test", to_layer="l2")
        assert result["expanded"] is True
        assert "microservices" in result["content"]

    def test_expand_nonexistent_topic(self, tmp_memory_dir):
        """expand should return expanded=False for unknown topic."""
        store = LayeredMemoryStore(tmp_memory_dir)
        result = store.expand("nonexistent", to_layer="l1")
        assert result["expanded"] is False

    def test_tree(self, tmp_memory_dir, sample_content):
        """tree should return a nested dict structure."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="meeting")

        tree = store.tree()
        assert "meeting" in tree
        assert L0_FILENAME in tree["meeting"]
        assert L1_FILENAME in tree["meeting"]
        assert L2_FILENAME in tree["meeting"]

    def test_remove(self, tmp_memory_dir, sample_content):
        """remove should delete the topic and its files."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="to_delete")

        assert store.remove("to_delete") is True
        assert store.get_l0("to_delete") is None
        assert not (Path(tmp_memory_dir) / "to_delete").exists()

    def test_stats(self, tmp_memory_dir, sample_content):
        """stats should return store statistics."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        store.ingest(str(source), topic="test")

        stats = store.stats()
        assert stats["total_entries"] == 1
        assert stats["total_l0_chars"] > 0
        assert stats["total_l1_chars"] > 0

    def test_ingest_directory(self, tmp_memory_dir):
        """ingest_directory should batch-ingest all matching files."""
        store = LayeredMemoryStore(tmp_memory_dir)

        # Create a source directory with multiple files
        src_dir = Path(tmp_memory_dir) / "sources"
        src_dir.mkdir()
        for i in range(5):
            (src_dir / f"note_{i}.md").write_text(
                f"# Note {i}\n\nThis is note number {i}.",
                encoding="utf-8",
            )

        count = store.ingest_directory(str(src_dir))
        assert count == 5
        assert len(store.list_topics()) == 5

    def test_index_persistence(self, tmp_memory_dir, sample_content):
        """Index should persist across store instances."""
        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")

        # First instance ingests
        store1 = LayeredMemoryStore(tmp_memory_dir)
        store1.ingest(str(source), topic="test")

        # Second instance should load the index
        store2 = LayeredMemoryStore(tmp_memory_dir)
        assert store2.get_l0("test") is not None
        assert store2.get_l0("test") == store1.get_l0("test")

    def test_l2_lazy_loading(self, tmp_memory_dir, sample_content):
        """L2 should be lazy-loaded when accessed."""
        store = LayeredMemoryStore(tmp_memory_dir)

        source = Path(tmp_memory_dir) / "source.md"
        source.write_text(sample_content, encoding="utf-8")
        entry = store.ingest(str(source), topic="test")

        # Simulate L2 not loaded (as if loaded from index)
        entry.l2 = ""
        entry.l2_loaded = False

        # get_l2 should read from disk
        l2 = store.get_l2("test")
        assert l2 is not None
        assert "microservices" in l2
        assert entry.l2_loaded is True


# ---------------------------------------------------------------------------
# Integration tests with BaseMemoryManager
# ---------------------------------------------------------------------------

class TestBaseMemoryManagerIntegration:
    """Test the layered memory integration in BaseMemoryManager."""

    def test_search_combined_includes_retrieval_path(self):
        """search_combined results should include retrieval_path field."""
        from yanzhiti.agents.memory.base_memory_manager import BaseMemoryManager

        # Create a minimal concrete implementation for testing
        class TestManager(BaseMemoryManager):
            async def start(self):
                self.init_layered_store()

            async def close(self):
                return True

            def get_memory_prompt(self):
                return ""

            def list_memory_tools(self):
                return []

            async def search(self, query, top_k=3, use_llm=False, **kwargs):
                return [
                    {
                        "memory": "test result",
                        "score": 0.9,
                        "metadata": {"backend": "test"},
                    }
                ]

        with tempfile.TemporaryDirectory(prefix="test_mgr_") as d:
            mgr = TestManager(working_dir=d, agent_id="test_agent")
            asyncio.run(mgr.start())

            results = asyncio.run(
                mgr.search_combined("test", include_layered=False)
            )
            assert len(results) > 0
            assert results[0].get("retrieval_path") == "private"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
