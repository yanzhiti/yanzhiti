# -*- coding: utf-8 -*-
"""Team memory manager — persist team-level collaboration experience.

Inspired by Ant Group Avernet's "留不住" solution:
- Collaboration processes are observed, recorded, and preserved
- Key decisions and consensus results become reusable artifacts
- Team memories are indexed by team_id, charter, and topic
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import ClassVar

from .._logging import logger

# ------------------------------------------------------------------
# Data model
# ------------------------------------------------------------------


@dataclass
class TeamMemoryEntry:
    """A single entry in the team's memory log."""

    team_id: str
    """The team this memory belongs to."""

    charter: str
    """Brief description of the team's mission (from TeamCreate)."""

    key: str
    """Short, searchable key — e.g. 'eda_layer_placement_v1'."""

    topic: str
    """Human-readable topic — e.g. 'Layer placement for EDA120 PCB'."""

    content: str
    """The actual memory content — a decision, lesson, or result."""

    entry_type: str = "decision"
    """Memory type: 'decision', 'consensus', 'lesson', 'result', 'handoff'."""

    author_id: str = ""
    """Agent ID of the contributor (if from a specific member)."""

    importance: float = 0.5
    """0.0–1.0 importance score (higher = more likely to be retrieved)."""

    tags: list[str] = field(default_factory=list)
    """Search tags — e.g. ['kicad', 'pcb', 'drc']."""

    created_at: str = field(default_factory=lambda: datetime.now().isoformat())

    source_context: str = ""
    """Brief context of when/why this memory was created."""


# ------------------------------------------------------------------
# Persistent file path
# ------------------------------------------------------------------

def _memory_dir() -> Path:
    """Get the team-memory storage directory."""
    from .._utils._env import DATA_ROOT

    root = Path(DATA_ROOT) if DATA_ROOT else Path.home() / ".yanzhiti"
    path = root / "team_memories"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _memory_file(team_id: str) -> Path:
    """Get the memory JSONL file for a specific team."""
    # Sanitize team_id for safe filename
    safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in team_id)
    return _memory_dir() / f"{safe_id}.jsonl"


# ------------------------------------------------------------------
# Manager
# ------------------------------------------------------------------


class TeamMemoryManager:
    """Manages team-level memories with keyword search and importance scoring.

    Single-instance (per-process) — each call is atomic at the file level.

    Usage::

        manager = TeamMemoryManager()

        # Save a team decision as memory
        entry = TeamMemoryEntry(
            team_id="team-001",
            charter="EDA120 PCB layout review",
            key="drc_power_trace_width",
            topic="DRC: Power trace width must be >= 0.5mm",
            content=(
                "Per DRC analysis, all power traces on layer 3 "
                "must have width >= 0.5mm to carry 2A safely. "
                "Thinner traces will fail thermal check."
            ),
            entry_type="decision",
            tags=["drc", "power", "pcb", "thermal"],
            importance=0.9,
        )
        await manager.save(entry)

        # Retrieve related memories
        results = await manager.search("team-001", "power trace width")
    """

    _instance: ClassVar[TeamMemoryManager | None] = None

    def __init__(self) -> None:
        self._cache: dict[str, list[TeamMemoryEntry]] = {}
        self._cache_dirty: set[str] = set()

    @classmethod
    def instance(cls) -> TeamMemoryManager:
        """Get or create the singleton manager."""
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ------------------------------------------------------------------
    # Save / load
    # ------------------------------------------------------------------

    async def save(self, entry: TeamMemoryEntry) -> None:
        """Persist a team memory entry (append to JSONL file + update cache)."""
        filepath = _memory_file(entry.team_id)

        # Load existing entries for dedup
        existing = await self._load_team(entry.team_id)

        # Check for duplicate key
        for e in existing:
            if e.key == entry.key and e.entry_type == entry.entry_type:
                # Update existing — replace
                logger.debug(
                    "[TeamMemory] Duplicate key '%s' for team '%s' — replacing",
                    entry.key, entry.team_id,
                )
                existing.remove(e)
                break

        existing.append(entry)

        # Write JSONL
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                for e in existing:
                    f.write(json.dumps(self._serialize(e), ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.error("[TeamMemory] Failed to write %s: %s", filepath, exc)
            raise

        self._cache[entry.team_id] = existing
        self._cache_dirty.discard(entry.team_id)
        logger.info(
            "[TeamMemory] Saved: team=%s key=%s type=%s importance=%.2f",
            entry.team_id, entry.key, entry.entry_type, entry.importance,
        )

    # ------------------------------------------------------------------
    # Search / retrieve
    # ------------------------------------------------------------------

    async def search(
        self,
        team_id: str,
        query: str,
        *,
        max_results: int = 10,
        min_importance: float = 0.0,
        entry_type: str | None = None,
        tags: list[str] | None = None,
    ) -> list[TeamMemoryEntry]:
        """Search team memories by keyword and filters.

        Scoring (simple TF-IDF–like):
        - Exact word matches in key, topic, content, tags
        - Weighted by importance
        - Boosted by tag match
        """
        entries = await self._load_team(team_id)
        if not entries:
            return []

        query_words = set(query.lower().split())

        scored: list[tuple[float, TeamMemoryEntry]] = []
        for e in entries:
            # Filters
            if e.importance < min_importance:
                continue
            if entry_type is not None and e.entry_type != entry_type:
                continue
            if tags is not None:
                if not any(t in e.tags for t in tags):
                    continue

            # Relevance scoring
            score = 0.0
            search_text = (
                f"{e.key} {e.topic} {e.content} {' '.join(e.tags)}"
            ).lower()
            search_words = set(search_text.split())

            for qw in query_words:
                if qw in search_text:
                    # Higher weight for topic/key matches
                    if qw in e.key.lower() or qw in e.topic.lower():
                        score += 3.0
                    elif qw in " ".join(e.tags).lower():
                        score += 2.0
                    else:
                        score += 1.0

            # Importance multiplier
            score *= (0.5 + e.importance)

            if score > 0:
                scored.append((score, e))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [e for _, e in scored[:max_results]]

    async def get_recent(
        self,
        team_id: str,
        limit: int = 20,
    ) -> list[TeamMemoryEntry]:
        """Get the most recent memories for a team (by creation time)."""
        entries = await self._load_team(team_id)
        entries.sort(key=lambda e: e.created_at, reverse=True)
        return entries[:limit]

    async def get_by_key(
        self,
        team_id: str,
        key: str,
    ) -> TeamMemoryEntry | None:
        """Get a specific memory by key."""
        entries = await self._load_team(team_id)
        for e in entries:
            if e.key == key:
                return e
        return None

    async def delete(self, team_id: str, key: str) -> bool:
        """Delete a memory by team_id + key."""
        entries = await self._load_team(team_id)
        new_entries = [e for e in entries if e.key != key]
        if len(new_entries) == len(entries):
            return False

        filepath = _memory_file(team_id)
        try:
            with open(filepath, "w", encoding="utf-8") as f:
                for e in new_entries:
                    f.write(json.dumps(self._serialize(e), ensure_ascii=False) + "\n")
            self._cache[team_id] = new_entries
            return True
        except OSError as exc:
            logger.error("[TeamMemory] Failed to delete '%s' from %s: %s", key, filepath, exc)
            return False

    # ------------------------------------------------------------------
    # Summary — for context injection into new TeamCreate
    # ------------------------------------------------------------------

    async def summarize_for_context(
        self,
        team_id: str,
        max_entries: int = 5,
    ) -> str:
        """Generate a concise summary of team memory for context injection.

        Returns an empty string if no relevant memories exist.
        """
        entries = await self.get_recent(team_id, limit=max_entries)
        if not entries:
            return ""

        # Sort by importance descending
        entries.sort(key=lambda e: e.importance, reverse=True)

        lines = ["## Team Memory (prior decisions & lessons)"]
        for i, e in enumerate(entries, 1):
            emoji = {"decision": "📋", "consensus": "🤝", "lesson": "📖",
                      "result": "✅", "handoff": "🔀"}.get(e.entry_type, "📌")
            lines.append(
                f"{i}. {emoji} **{e.topic}** (importance: {e.importance:.0%})\n"
                f"   {e.content[:200]}{'...' if len(e.content) > 200 else ''}"
            )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Internal — file I/O
    # ------------------------------------------------------------------

    async def _load_team(self, team_id: str) -> list[TeamMemoryEntry]:
        """Load all memory entries for a team."""
        if team_id in self._cache and team_id not in self._cache_dirty:
            return list(self._cache[team_id])

        filepath = _memory_file(team_id)
        if not filepath.exists():
            self._cache[team_id] = []
            self._cache_dirty.discard(team_id)
            return []

        entries: list[TeamMemoryEntry] = []
        try:
            for line in filepath.read_text(encoding="utf-8").strip().split("\n"):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                    entries.append(self._deserialize(obj))
                except (json.JSONDecodeError, KeyError) as exc:
                    logger.warning(
                        "[TeamMemory] Corrupt entry in %s: %s",
                        filepath, exc,
                    )
        except OSError as exc:
            logger.error("[TeamMemory] Failed to read %s: %s", filepath, exc)
            return []

        self._cache[team_id] = entries
        self._cache_dirty.discard(team_id)
        return entries

    @staticmethod
    def _serialize(entry: TeamMemoryEntry) -> dict:
        return {
            "team_id": entry.team_id,
            "charter": entry.charter,
            "key": entry.key,
            "topic": entry.topic,
            "content": entry.content,
            "entry_type": entry.entry_type,
            "author_id": entry.author_id,
            "importance": entry.importance,
            "tags": entry.tags,
            "created_at": entry.created_at,
            "source_context": entry.source_context,
        }

    @staticmethod
    def _deserialize(obj: dict) -> TeamMemoryEntry:
        return TeamMemoryEntry(
            team_id=obj["team_id"],
            charter=obj.get("charter", ""),
            key=obj["key"],
            topic=obj["topic"],
            content=obj["content"],
            entry_type=obj.get("entry_type", "decision"),
            author_id=obj.get("author_id", ""),
            importance=obj.get("importance", 0.5),
            tags=obj.get("tags", []),
            created_at=obj.get("created_at", ""),
            source_context=obj.get("source_context", ""),
        )
