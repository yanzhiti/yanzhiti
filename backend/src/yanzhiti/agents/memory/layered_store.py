# -*- coding: utf-8 -*-
"""Layered memory store — OpenViking-inspired three-tier loading.

Each memory entry is materialised into three layers so the agent can
**expand on demand** instead of always loading full content:

* **L0** — one-sentence summary (~100 tokens).
  Cheap scan: the agent reads all L0s first to decide what's relevant.

* **L1** — overview / key-points (~2000 tokens).
  Medium detail: headings, bullet points, first paragraph of each section.

* **L2** — full original content.
  Loaded only when the agent explicitly requests it.

This mirrors how a human reads: title → table of contents → full text.
The design goal is **reduce input token consumption by up to 91%**
(OpenViking benchmark) while keeping retrieval quality high.

Storage layout (on disk)::

    <memory_dir>/
    ├── <topic>/
    │   ├── L0.md          # one-sentence summary
    │   ├── L1.md          # overview / key points
    │   └── L2.md          # full content (or symlink to source)
    └── _index.json        # layer metadata cache

The store is **storage-agnostic**: it operates on plain files and a JSON
sidecar, so it layers cleanly on top of the existing ReMe / AgentMdManager
without any schema migration.

L0 generation uses an injected ``summarizer`` callable (defaults to a
heuristic extractor).  When an LLM is available the manager can plug in
a real summarizer; the heuristic fallback keeps the system functional
with zero extra dependencies.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

L0_FILENAME = "L0.md"
L1_FILENAME = "L1.md"
L2_FILENAME = "L2.md"
INDEX_FILENAME = "_layered_index.json"

#: Approximate token limits per layer (chars / 3.5 for mixed zh/en).
L0_MAX_CHARS = 350        # ~100 tokens
L1_MAX_CHARS = 7000       # ~2000 tokens
L2_MAX_DISPLAY_CHARS = 50000  # safety cap for display

#: Skip these directories when scanning for memory files.
_SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", ".venv", "venv",
    "dist", "build", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "mem_metadata", "mem_session",
}

#: File extensions eligible for layered processing.
_TEXT_EXTS = {".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".py",
              ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".sh",
              ".rs", ".go", ".java", ".c", ".cpp", ".h", ".toml", ".ini",
              ".cfg", ".log", ".csv"}

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

#: Summarizer callable: (content, target_layer) -> summary text.
Summarizer = Callable[[str, str], str]


@dataclass
class LayeredEntry:
    """One memory entry with its three layers."""

    topic: str                         # directory name / topic key
    source_path: str                   # original file path (L2 source)
    l0: str = ""                       # one-sentence summary
    l1: str = ""                       # overview / key points
    l2: str = ""                       # full content (lazy-loaded)
    l2_loaded: bool = False            # whether L2 has been read from disk
    content_hash: str = ""             # hash of L2 for change detection
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_index_dict(self) -> dict[str, Any]:
        """Serialize to the JSON sidecar format (excludes L2 body)."""
        return {
            "topic": self.topic,
            "source_path": self.source_path,
            "l0": self.l0,
            "l1": self.l1,
            "content_hash": self.content_hash,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_index_dict(cls, d: dict[str, Any]) -> "LayeredEntry":
        return cls(
            topic=d["topic"],
            source_path=d["source_path"],
            l0=d.get("l0", ""),
            l1=d.get("l1", ""),
            content_hash=d.get("content_hash", ""),
            created_at=d.get("created_at", time.time()),
            updated_at=d.get("updated_at", time.time()),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# Heuristic summarizers (zero-dependency fallback)
# ---------------------------------------------------------------------------

def _heuristic_l0(content: str) -> str:
    """Extract a one-sentence summary from *content*.

    Strategy (in priority order):
    1. First non-empty line that looks like a heading or topic sentence.
    2. First sentence of the first paragraph.
    3. Truncated first 100 characters.
    """
    if not content or not content.strip():
        return "(empty)"

    lines = content.strip().split("\n")
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        # Markdown heading → use it (strip leading #)
        if stripped.startswith("#"):
            text = stripped.lstrip("#").strip()
            if text:
                return text[:L0_MAX_CHARS]
        # Frontmatter --- skip
        if stripped == "---":
            continue
        # First real sentence
        if len(stripped) > 10:
            # Find first sentence boundary
            for boundary in ("。", ". ", "！", "！", "?", "？", "\n"):
                idx = stripped.find(boundary)
                if 10 < idx < L0_MAX_CHARS:
                    return stripped[:idx + 1].strip()
            return stripped[:L0_MAX_CHARS].strip()
    return content.strip()[:L0_MAX_CHARS]


def _heuristic_l1(content: str) -> str:
    """Extract an overview (~2000 tokens) from *content*.

    Strategy:
    1. All Markdown headings + their immediately following paragraph.
    2. First 2-3 lines of each section.
    3. Bullet points / numbered lists.
    4. Truncate to L1_MAX_CHARS.
    """
    if not content or not content.strip():
        return "(empty)"

    lines = content.split("\n")
    result_parts: list[str] = []
    current_char_count = 0

    # Strip frontmatter if present
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start_idx = i + 1
                break

    in_code_block = False
    for i in range(start_idx, len(lines)):
        line = lines[i]
        stripped = line.strip()

        # Track code blocks
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            if not in_code_block and current_char_count < L1_MAX_CHARS:
                result_parts.append(line)
                current_char_count += len(line)
            continue

        if in_code_block:
            continue

        if not stripped:
            continue

        # Always include headings
        if stripped.startswith("#"):
            if current_char_count + len(line) > L1_MAX_CHARS:
                break
            result_parts.append(line)
            current_char_count += len(line) + 1
            # Include the next non-empty line (first paragraph)
            for j in range(i + 1, min(i + 4, len(lines))):
                next_line = lines[j].strip()
                if next_line and not next_line.startswith("#"):
                    if current_char_count + len(next_line) > L1_MAX_CHARS:
                        break
                    result_parts.append(next_line)
                    current_char_count += len(next_line) + 1
                    break
            continue

        # Include bullet points and numbered lists
        if stripped.startswith(("-", "*", "+")) or re.match(
            r"^\d+\.", stripped
        ):
            if current_char_count + len(line) > L1_MAX_CHARS:
                break
            result_parts.append(line)
            current_char_count += len(line) + 1
            continue

    if not result_parts:
        # Fallback: first L1_MAX_CHARS of content
        return content.strip()[:L1_MAX_CHARS]

    return "\n".join(result_parts)[:L1_MAX_CHARS]


# ---------------------------------------------------------------------------
# LayeredMemoryStore
# ---------------------------------------------------------------------------

class LayeredMemoryStore:
    """Three-tier (L0/L1/L2) memory store backed by filesystem.

    Args:
        memory_dir: Root directory for layered memory files.
        summarizer: Optional callable ``(content, layer) -> str`` for
            custom L0/L1 generation (e.g. LLM-based).  When ``None``,
            the heuristic extractors are used.
    """

    def __init__(
        self,
        memory_dir: str | Path,
        summarizer: Optional[Summarizer] = None,
    ) -> None:
        self._root = Path(memory_dir).expanduser().resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._index_path = self._root / INDEX_FILENAME
        self._summarizer = summarizer
        self._entries: dict[str, LayeredEntry] = {}
        self._load_index()

    # ------------------------------------------------------------------
    # Index persistence
    # ------------------------------------------------------------------

    def _load_index(self) -> None:
        """Load the JSON sidecar index from disk."""
        if not self._index_path.exists():
            return
        try:
            data = json.loads(self._index_path.read_text(encoding="utf-8"))
            for item in data.get("entries", []):
                entry = LayeredEntry.from_index_dict(item)
                self._entries[entry.topic] = entry
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            logger.warning("Layered index load failed: %s", exc)

    def _save_index(self) -> None:
        """Persist the index to disk."""
        data = {
            "version": 1,
            "entries": [
                e.to_index_dict() for e in self._entries.values()
            ],
        }
        try:
            self._index_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.warning("Layered index save failed: %s", exc)

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------

    @staticmethod
    def _content_hash(content: str) -> str:
        return hashlib.sha256(
            content.encode("utf-8", errors="replace"),
        ).hexdigest()[:16]

    def _generate_l0(self, content: str) -> str:
        if self._summarizer:
            try:
                return self._summarizer(content, "l0")[:L0_MAX_CHARS]
            except Exception as exc:
                logger.warning("Custom L0 summarizer failed: %s", exc)
        return _heuristic_l0(content)

    def _generate_l1(self, content: str) -> str:
        if self._summarizer:
            try:
                return self._summarizer(content, "l1")[:L1_MAX_CHARS]
            except Exception as exc:
                logger.warning("Custom L1 summarizer failed: %s", exc)
        return _heuristic_l1(content)

    def ingest(
        self,
        source_path: str | Path,
        topic: Optional[str] = None,
        content: Optional[str] = None,
        **metadata: Any,
    ) -> LayeredEntry:
        """Ingest a file into the layered store.

        If the content hash is unchanged, the existing layers are kept
        (skip re-generation).

        Args:
            source_path: Path to the original file.
            topic: Topic key for the entry.  Defaults to the filename
                stem.
            content: Pre-read content.  If ``None``, reads from
                ``source_path``.
            **metadata: Extra metadata stored in the index.

        Returns:
            The created or updated :class:`LayeredEntry`.
        """
        source = Path(source_path)
        if topic is None:
            topic = source.stem

        if content is None:
            try:
                content = source.read_text(
                    encoding="utf-8", errors="ignore",
                )
            except OSError:
                content = ""

        new_hash = self._content_hash(content)

        # Check if content unchanged
        existing = self._entries.get(topic)
        if (
            existing
            and existing.content_hash == new_hash
            and existing.source_path == str(source)
        ):
            # Update metadata only
            existing.metadata.update(metadata)
            self._save_index()
            return existing

        # Generate layers
        l0 = self._generate_l0(content)
        l1 = self._generate_l1(content)

        now = time.time()
        entry = LayeredEntry(
            topic=topic,
            source_path=str(source),
            l0=l0,
            l1=l1,
            l2=content,
            l2_loaded=True,
            content_hash=new_hash,
            created_at=existing.created_at if existing else now,
            updated_at=now,
            metadata=metadata or (existing.metadata if existing else {}),
        )

        # Write layer files to disk
        topic_dir = self._root / topic
        topic_dir.mkdir(parents=True, exist_ok=True)
        (topic_dir / L0_FILENAME).write_text(l0, encoding="utf-8")
        (topic_dir / L1_FILENAME).write_text(l1, encoding="utf-8")
        # L2 is written as well for direct file access
        (topic_dir / L2_FILENAME).write_text(
            content[:L2_MAX_DISPLAY_CHARS], encoding="utf-8",
        )

        self._entries[topic] = entry
        self._save_index()
        logger.info(
            "LayeredMemory ingested '%s' (L0=%d chars, L1=%d chars)",
            topic, len(l0), len(l1),
        )
        return entry

    def ingest_directory(
        self,
        source_dir: str | Path,
        pattern: str = "**/*.md",
    ) -> int:
        """Batch-ingest all matching files from a directory.

        Returns the number of entries ingested (including skipped/unchanged).
        """
        source = Path(source_dir).expanduser().resolve()
        if not source.is_dir():
            return 0
        count = 0
        for p in source.glob(pattern):
            if not p.is_file():
                continue
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            if p.suffix.lower() not in _TEXT_EXTS and p.suffix.lower():
                continue
            try:
                self.ingest(p)
                count += 1
            except Exception as exc:
                logger.warning(
                    "LayeredMemory ingest failed for %s: %s", p, exc,
                )
        return count

    # ------------------------------------------------------------------
    # Retrieval
    # ------------------------------------------------------------------

    def list_topics(self) -> list[dict[str, Any]]:
        """Return all topics with their L0 summaries (lightweight listing)."""
        return [
            {
                "topic": e.topic,
                "l0": e.l0,
                "source_path": e.source_path,
                "updated_at": e.updated_at,
            }
            for e in sorted(
                self._entries.values(),
                key=lambda x: x.updated_at,
                reverse=True,
            )
        ]

    def get_l0(self, topic: str) -> Optional[str]:
        """Return the L0 summary for *topic*."""
        entry = self._entries.get(topic)
        return entry.l0 if entry else None

    def get_l1(self, topic: str) -> Optional[str]:
        """Return the L1 overview for *topic*."""
        entry = self._entries.get(topic)
        return entry.l1 if entry else None

    def get_l2(
        self,
        topic: str,
        max_chars: int = L2_MAX_DISPLAY_CHARS,
    ) -> Optional[str]:
        """Return the full content (L2) for *topic*.

        L2 is lazy-loaded: if the entry's L2 hasn't been read yet, it
        reads from the on-disk layer file (or the original source).
        """
        entry = self._entries.get(topic)
        if entry is None:
            return None
        if not entry.l2_loaded:
            l2_path = self._root / topic / L2_FILENAME
            if l2_path.exists():
                entry.l2 = l2_path.read_text(
                    encoding="utf-8", errors="ignore",
                )
            else:
                try:
                    entry.l2 = Path(entry.source_path).read_text(
                        encoding="utf-8", errors="ignore",
                    )
                except OSError:
                    entry.l2 = ""
            entry.l2_loaded = True
        return entry.l2[:max_chars]

    def get_entry(self, topic: str) -> Optional[LayeredEntry]:
        """Return the full entry for *topic*."""
        return self._entries.get(topic)

    def expand(
        self,
        topic: str,
        from_layer: str = "l0",
        to_layer: str = "l1",
    ) -> dict[str, Any]:
        """Expand a topic from one layer to a deeper one.

        Args:
            topic: Topic key.
            from_layer: Current layer the agent has seen ("l0" or "l1").
            to_layer: Target layer ("l1" or "l2").

        Returns:
            Dict with ``topic``, ``layer``, ``content``, and ``expanded``
            flag.
        """
        entry = self._entries.get(topic)
        if entry is None:
            return {
                "topic": topic,
                "layer": to_layer,
                "content": "",
                "expanded": False,
                "error": "topic not found",
            }

        content_map = {
            "l0": entry.l0,
            "l1": entry.l1,
            "l2": self.get_l2(topic) or "",
        }
        content = content_map.get(to_layer, "")
        return {
            "topic": topic,
            "layer": to_layer,
            "content": content,
            "expanded": True,
        }

    # ------------------------------------------------------------------
    # Search (over L0+L1 — never L2 to keep token cost bounded)
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        top_k: int = 5,
        search_layer: str = "l0",
    ) -> list[dict[str, Any]]:
        """Search across L0 (or L1) summaries and return ranked results.

        Uses a simple TF-based lexical match.  For production use, plug
        in a vector retriever via ``set_external_searcher``.

        Args:
            query: Search query.
            top_k: Maximum results.
            search_layer: Which layer to search over ("l0" or "l1").
                L0 search is cheapest; L1 search catches more detail.
        """
        query_tokens = self._tokenize(query)
        if not query_tokens:
            return []

        results: list[dict[str, Any]] = []
        for topic, entry in self._entries.items():
            search_text = (
                entry.l0 if search_layer == "l0" else entry.l1
            )
            entry_tokens = self._tokenize(search_text)
            if not entry_tokens:
                continue
            # Simple overlap score
            overlap = len(
                set(query_tokens) & set(entry_tokens),
            )
            if overlap == 0:
                continue
            score = overlap / max(
                1.0, len(set(query_tokens)),
            )
            results.append({
                "topic": topic,
                "score": round(score, 4),
                "l0": entry.l0,
                "source_path": entry.source_path,
                "layer": search_layer,
            })

        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """Tokenize for search: lowercase ASCII + CJK bigrams."""
        toks = re.findall(r"[a-z0-9_]{2,}", text.lower())
        for seg in re.findall(r"[\u4e00-\u9fff]+", text):
            toks.append(seg)
            for i in range(len(seg) - 1):
                toks.append(seg[i: i + 2])
        return toks

    # ------------------------------------------------------------------
    # Tree view (OpenViking-style file-system browsing)
    # ------------------------------------------------------------------

    def tree(self) -> dict[str, Any]:
        """Return a nested dict representing the memory directory tree.

        Each topic is a folder with L0.md, L1.md, L2.md leaves.
        """
        tree: dict[str, Any] = {}
        for topic, entry in sorted(self._entries.items()):
            tree[topic] = {
                L0_FILENAME: None,  # leaf
                L1_FILENAME: None,
                L2_FILENAME: None,
                "_l0": entry.l0,
                "_source": entry.source_path,
                "_updated_at": entry.updated_at,
            }
        return tree

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------

    def remove(self, topic: str) -> bool:
        """Remove a topic and its layer files."""
        entry = self._entries.pop(topic, None)
        if entry is None:
            return False
        topic_dir = self._root / topic
        if topic_dir.exists():
            import shutil
            shutil.rmtree(topic_dir, ignore_errors=True)
        self._save_index()
        return True

    def stats(self) -> dict[str, Any]:
        """Return store statistics."""
        return {
            "total_entries": len(self._entries),
            "total_l0_chars": sum(len(e.l0) for e in self._entries.values()),
            "total_l1_chars": sum(len(e.l1) for e in self._entries.values()),
            "root_dir": str(self._root),
        }

    def rebuild_all(self) -> int:
        """Re-generate L0/L1 for all entries (re-read from source).

        Useful after upgrading the summarizer or when the source files
        have changed externally.
        """
        count = 0
        topics = list(self._entries.keys())
        for topic in topics:
            entry = self._entries[topic]
            source = Path(entry.source_path)
            if not source.exists():
                logger.warning(
                    "LayeredMemory rebuild: source missing for '%s': %s",
                    topic, source,
                )
                continue
            try:
                content = source.read_text(
                    encoding="utf-8", errors="ignore",
                )
                # Force re-generation by clearing the hash
                entry.content_hash = ""
                self.ingest(source, topic=topic, content=content)
                count += 1
            except Exception as exc:
                logger.warning(
                    "LayeredMemory rebuild failed for '%s': %s",
                    topic, exc,
                )
        return count


__all__ = [
    "LayeredEntry",
    "LayeredMemoryStore",
    "Summarizer",
    "L0_FILENAME",
    "L1_FILENAME",
    "L2_FILENAME",
]
