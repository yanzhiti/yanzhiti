# -*- coding: utf-8 -*-
"""SQLite-backed memory store with FTS5 full-text search.

Provides a unified storage layer for:
- entries: memory entries (JSON-backed legacy data)
- observations: tool-call-level structured observations
- episodes: session-level memory groups
- links: memory associations
- decisions: three-value decision records

Uses FTS5 virtual tables for full-text search.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Dict, Any, List, Iterator

logger = logging.getLogger(__name__)


SCHEMA_SQL = """
-- Memory entries (legacy JSON-backed data)
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT UNIQUE NOT NULL,
    content TEXT NOT NULL,
    metadata TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

-- Observations (tool-call-level structured observations)
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_name TEXT NOT NULL,
    tool_input TEXT,
    tool_response TEXT,
    confidence REAL DEFAULT 1.0,
    uncertainty REAL DEFAULT 0.0,
    risk_level TEXT DEFAULT 'low',
    compressed INTEGER DEFAULT 0,
    content_hash TEXT,
    episode_id INTEGER,
    metadata TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    FOREIGN KEY (episode_id) REFERENCES episodes(id)
);
-- Episodes (session-level memory groups)
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    context TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    metadata TEXT DEFAULT '{}'
);

-- Links (memory associations)
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type TEXT NOT NULL,
    source_id INTEGER NOT NULL,
    target_type TEXT NOT NULL,
    target_id INTEGER NOT NULL,
    relation TEXT NOT NULL,
    weight REAL DEFAULT 1.0,
    metadata TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    UNIQUE(source_type, source_id, target_type, target_id, relation)
);
-- Decisions (three-value decision records)
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_value TEXT NOT NULL,
    uncertainty REAL NOT NULL,
    strategy TEXT,
    resolved_value TEXT,
    resolution TEXT,
    reason TEXT,
    context TEXT,
    metadata TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    resolved_at REAL
);
-- FTS5 virtual tables
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(
    key, content, content='entries', content_rowid='id'
);

CREATE VIRTUAL TABLE IF NOT EXISTS observations_fts USING fts5(
    tool_name, tool_input, tool_response, content='observations', content_rowid='id'
);

-- Indexes
CREATE INDEX IF NOT EXISTS idx_observations_tool ON observations(tool_name);
CREATE INDEX IF NOT EXISTS idx_observations_created ON observations(created_at);
CREATE INDEX IF NOT EXISTS idx_observations_compressed ON observations(compressed);
CREATE INDEX IF NOT EXISTS idx_observations_hash ON observations(content_hash);
CREATE INDEX IF NOT EXISTS idx_observations_episode ON observations(episode_id);
CREATE INDEX IF NOT EXISTS idx_decisions_value ON decisions(decision_value);
CREATE INDEX IF NOT EXISTS idx_decisions_created ON decisions(created_at);
CREATE INDEX IF NOT EXISTS idx_links_source ON links(source_type, source_id);
CREATE INDEX IF NOT EXISTS idx_links_target ON links(target_type, target_id);

CREATE TRIGGER IF NOT EXISTS entries_ai AFTER INSERT ON entries BEGIN
    INSERT INTO entries_fts(rowid, key, content) VALUES (new.id, new.key, new.content);
END;

CREATE TRIGGER IF NOT EXISTS entries_ad AFTER DELETE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, key, content) VALUES('delete', old.id, old.key, old.content);
END;

CREATE TRIGGER IF NOT EXISTS entries_au AFTER UPDATE ON entries BEGIN
    INSERT INTO entries_fts(entries_fts, rowid, key, content) VALUES('delete', old.id, old.key, old.content);
    INSERT INTO entries_fts(rowid, key, content) VALUES (new.id, new.key, new.content);
END;

CREATE TRIGGER IF NOT EXISTS observations_ai AFTER INSERT ON observations BEGIN
    INSERT INTO observations_fts(rowid, tool_name, tool_input, tool_response)
    VALUES (new.id, new.tool_name, new.tool_input, new.tool_response);
END;

CREATE TRIGGER IF NOT EXISTS observations_ad AFTER DELETE ON observations BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, tool_name, tool_input, tool_response)
    VALUES('delete', old.id, old.tool_name, old.tool_input, old.tool_response);
END;

CREATE TRIGGER IF NOT EXISTS observations_au AFTER UPDATE ON observations BEGIN
    INSERT INTO observations_fts(observations_fts, rowid, tool_name, tool_input, tool_response)
    VALUES('delete', old.id, old.tool_name, old.tool_input, old.tool_response);
    INSERT INTO observations_fts(rowid, tool_name, tool_input, tool_response)
    VALUES (new.id, new.tool_name, new.tool_input, new.tool_response);
END;
"""


@dataclass
class Observation:
    """Structured observation from a tool call."""
    tool_name: str
    tool_input: Optional[str] = None
    tool_response: Optional[str] = None
    confidence: float = 1.0
    uncertainty: float = 0.0
    risk_level: str = "low"
    compressed: bool = False
    content_hash: Optional[str] = None
    episode_id: Optional[int] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None
    created_at: Optional[float] = None


@dataclass
class Episode:
    """Session-level memory group."""
    name: str
    context: Optional[str] = None
    started_at: Optional[float] = None
    ended_at: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None


@dataclass
class DecisionRecord:
    """Three-value decision record."""
    decision_value: str
    uncertainty: float
    strategy: Optional[str] = None
    resolved_value: Optional[str] = None
    resolution: Optional[str] = None
    reason: Optional[str] = None
    context: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None
    created_at: Optional[float] = None
    resolved_at: Optional[float] = None


@dataclass
class MemoryEntry:
    """Legacy JSON-backed memory entry."""
    key: str
    content: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    id: Optional[int] = None
    created_at: Optional[float] = None
    updated_at: Optional[float] = None


class SQLiteStore:
    """Unified SQLite memory store with FTS5 support.

    Thread-safe via RLock. Persists to a file path or in-memory (":memory:").
    Provides CRUD for entries, observations, episodes, decisions, and links,
    plus FTS5-based search across entries and observations.
    """

    def __init__(self, db_path: str = ":memory:"):
        self._lock = threading.RLock()
        # ":memory:" is per-connection; substitute temp file for shared state
        if db_path == ":memory:":
            import tempfile
            tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
            tmp.close()
            self.db_path = tmp.name
        else:
            self.db_path = db_path
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        # Ensure parent directory exists for file-backed databases
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    # ------------------------------------------------------------------
    # Initialization and connection management
    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            conn.commit()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            self.db_path,
            detect_types=sqlite3.PARSE_DECLTYPES,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.DatabaseError:
            # In-memory or read-only DBs may not support WAL
            pass
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Entries (legacy JSON-backed)
    # ------------------------------------------------------------------
    def put_entry(self, key: str, content: str,
                  metadata: Optional[Dict[str, Any]] = None) -> MemoryEntry:
        meta = metadata or {}
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "SELECT id, created_at FROM entries WHERE key = ?", (key,)
            )
            row = cur.fetchone()
            if row:
                conn.execute(
                    "UPDATE entries SET content=?, metadata=?, updated_at=? "
                    "WHERE id=?",
                    (content, json.dumps(meta, ensure_ascii=False), now, row["id"]),
                )
                entry = MemoryEntry(
                    key=key, content=content, metadata=meta,
                    id=row["id"], created_at=row["created_at"], updated_at=now,
                )
            else:
                cur = conn.execute(
                    "INSERT INTO entries(key, content, metadata, created_at, updated_at) "
                    "VALUES(?,?,?,?,?)",
                    (key, content, json.dumps(meta, ensure_ascii=False), now, now),
                )
                entry = MemoryEntry(
                    key=key, content=content, metadata=meta,
                    id=cur.lastrowid, created_at=now, updated_at=now,
                )
            conn.commit()
        return entry

    def get_entry(self, key: str) -> Optional[MemoryEntry]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM entries WHERE key=?", (key,)
            ).fetchone()
        if not row:
            return None
        return MemoryEntry(
            key=row["key"],
            content=row["content"],
            metadata=json.loads(row["metadata"] or "{}"),
            id=row["id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def list_entries(self, limit: int = 100, offset: int = 0) -> List[MemoryEntry]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM entries ORDER BY updated_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        return [self._row_to_entry(r) for r in rows]

    def delete_entry(self, key: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM entries WHERE key=?", (key,))
            conn.commit()
            return cur.rowcount > 0

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> MemoryEntry:
        return MemoryEntry(
            key=row["key"],
            content=row["content"],
            metadata=json.loads(row["metadata"] or "{}"),
            id=row["id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------
    # Observations (tool-call-level)
    # ------------------------------------------------------------------
    def add_observation(self, obs: Observation) -> Observation:
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO observations("
                "tool_name, tool_input, tool_response, confidence, uncertainty,"
                " risk_level, compressed, content_hash, episode_id, metadata, created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    obs.tool_name,
                    obs.tool_input,
                    obs.tool_response,
                    float(obs.confidence),
                    float(obs.uncertainty),
                    obs.risk_level,
                    1 if obs.compressed else 0,
                    obs.content_hash,
                    obs.episode_id,
                    json.dumps(obs.metadata or {}, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
            obs.id = cur.lastrowid
            obs.created_at = now
        return obs

    def get_observation(self, obs_id: int) -> Optional[Observation]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM observations WHERE id=?", (obs_id,)
            ).fetchone()
        if not row:
            return None
        return self._row_to_observation(row)

    def list_observations(
        self,
        tool_name: Optional[str] = None,
        episode_id: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Observation]:
        sql = "SELECT * FROM observations WHERE 1=1"
        params: List[Any] = []
        if tool_name:
            sql += " AND tool_name=?"
            params.append(tool_name)
        if episode_id is not None:
            sql += " AND episode_id=?"
            params.append(episode_id)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_observation(r) for r in rows]

    def mark_observation_compressed(self, obs_id: int) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE observations SET compressed=1 WHERE id=?", (obs_id,)
            )
            conn.commit()

    def find_observation_by_hash(self, content_hash: str) -> Optional[Observation]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM observations WHERE content_hash=? "
                "ORDER BY created_at DESC LIMIT 1",
                (content_hash,),
            ).fetchone()
        return self._row_to_observation(row) if row else None

    @staticmethod
    def _row_to_observation(row: sqlite3.Row) -> Observation:
        return Observation(
            tool_name=row["tool_name"],
            tool_input=row["tool_input"],
            tool_response=row["tool_response"],
            confidence=row["confidence"],
            uncertainty=row["uncertainty"],
            risk_level=row["risk_level"],
            compressed=bool(row["compressed"]),
            content_hash=row["content_hash"],
            episode_id=row["episode_id"],
            metadata=json.loads(row["metadata"] or "{}"),
            id=row["id"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------
    # Episodes (session-level grouping)
    # ------------------------------------------------------------------
    def start_episode(self, name: str,
                      context: Optional[str] = None,
                      metadata: Optional[Dict[str, Any]] = None) -> Episode:
        now = time.time()
        meta = metadata or {}
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO episodes(name, context, started_at, metadata) "
                "VALUES(?,?,?,?)",
                (name, context, now, json.dumps(meta, ensure_ascii=False)),
            )
            conn.commit()
            ep = Episode(
                name=name, context=context, started_at=now,
                ended_at=None, metadata=meta, id=cur.lastrowid,
            )
        return ep

    def end_episode(self, episode_id: int) -> Optional[Episode]:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE episodes SET ended_at=? WHERE id=?", (now, episode_id)
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM episodes WHERE id=?", (episode_id,)
            ).fetchone()
        if not row:
            return None
        return self._row_to_episode(row)

    def get_episode(self, episode_id: int) -> Optional[Episode]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM episodes WHERE id=?", (episode_id,)
            ).fetchone()
        return self._row_to_episode(row) if row else None

    @staticmethod
    def _row_to_episode(row: sqlite3.Row) -> Episode:
        return Episode(
            name=row["name"],
            context=row["context"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            metadata=json.loads(row["metadata"] or "{}"),
            id=row["id"],
        )

    # ------------------------------------------------------------------
    # Decisions (three-value records)
    # ------------------------------------------------------------------
    def record_decision(self, dec: DecisionRecord) -> DecisionRecord:
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO decisions("
                "decision_value, uncertainty, strategy, resolved_value, resolution,"
                " reason, context, metadata, created_at"
                ") VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    dec.decision_value,
                    float(dec.uncertainty),
                    dec.strategy,
                    dec.resolved_value,
                    dec.resolution,
                    dec.reason,
                    dec.context,
                    json.dumps(dec.metadata or {}, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
            dec.id = cur.lastrowid
            dec.created_at = now
        return dec

    def resolve_decision(self, decision_id: int, resolved_value: str,
                        resolution: str, reason: Optional[str] = None) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE decisions SET resolved_value=?, resolution=?, reason=?, "
                "resolved_at=? WHERE id=?",
                (resolved_value, resolution, reason, now, decision_id),
            )
            conn.commit()

    def list_decisions(
        self,
        decision_value: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[DecisionRecord]:
        sql = "SELECT * FROM decisions WHERE 1=1"
        params: List[Any] = []
        if decision_value:
            sql += " AND decision_value=?"
            params.append(decision_value)
        sql += " ORDER BY created_at DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_decision(r) for r in rows]

    def unresolved_grey_decisions(self, limit: int = 100) -> List[DecisionRecord]:
        return self.list_decisions(decision_value="grey", limit=limit)

    @staticmethod
    def _row_to_decision(row: sqlite3.Row) -> DecisionRecord:
        return DecisionRecord(
            decision_value=row["decision_value"],
            uncertainty=row["uncertainty"],
            strategy=row["strategy"],
            resolved_value=row["resolved_value"],
            resolution=row["resolution"],
            reason=row["reason"],
            context=row["context"],
            metadata=json.loads(row["metadata"] or "{}"),
            id=row["id"],
            created_at=row["created_at"],
            resolved_at=row["resolved_at"],
        )

    # ------------------------------------------------------------------
    # Links (memory associations)
    # ------------------------------------------------------------------
    def add_link(self, source_type: str, source_id: int,
                 target_type: str, target_id: int,
                 relation: str, weight: float = 1.0,
                 metadata: Optional[Dict[str, Any]] = None) -> int:
        now = time.time()
        meta = metadata or {}
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO links("
                "source_type, source_id, target_type, target_id, relation, weight,"
                " metadata, created_at"
                ") VALUES(?,?,?,?,?,?,?,?)",
                (source_type, source_id, target_type, target_id,
                 relation, weight, json.dumps(meta, ensure_ascii=False), now),
            )
            conn.commit()
            return cur.lastrowid or 0

    def list_links(self, source_type: Optional[str] = None,
                   source_id: Optional[int] = None,
                   target_type: Optional[str] = None,
                   target_id: Optional[int] = None,
                   relation: Optional[str] = None,
                   limit: int = 100) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM links WHERE 1=1"
        params: List[Any] = []
        if source_type:
            sql += " AND source_type=?"
            params.append(source_type)
        if source_id is not None:
            sql += " AND source_id=?"
            params.append(source_id)
        if target_type:
            sql += " AND target_type=?"
            params.append(target_type)
        if target_id is not None:
            sql += " AND target_id=?"
            params.append(target_id)
        if relation:
            sql += " AND relation=?"
            params.append(relation)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # FTS5 search
    # ------------------------------------------------------------------
    def search_entries(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        if not query.strip():
            return []
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    "SELECT e.* FROM entries_fts f "
                    "JOIN entries e ON e.id = f.rowid "
                    "WHERE entries_fts MATCH ? "
                    "ORDER BY rank LIMIT ?",
                    (query, limit),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                logger.warning("FTS query failed: %s", exc)
                return []
        return [dict(r) for r in rows]

    def search_observations(self, query: str, limit: int = 20) -> List[Dict[str, Any]]:
        if not query.strip():
            return []
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(
                    "SELECT o.* FROM observations_fts f "
                    "JOIN observations o ON o.id = f.rowid "
                    "WHERE observations_fts MATCH ? "
                    "ORDER BY rank LIMIT ?",
                    (query, limit),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                logger.warning("FTS query failed: %s", exc)
                return []
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Statistics and maintenance
    # ------------------------------------------------------------------
    def stats(self) -> Dict[str, int]:
        with self._lock, self._connect() as conn:
            return {
                "entries": conn.execute("SELECT COUNT(*) c FROM entries").fetchone()["c"],
                "observations": conn.execute("SELECT COUNT(*) c FROM observations").fetchone()["c"],
                "episodes": conn.execute("SELECT COUNT(*) c FROM episodes").fetchone()["c"],
                "decisions": conn.execute("SELECT COUNT(*) c FROM decisions").fetchone()["c"],
                "links": conn.execute("SELECT COUNT(*) c FROM links").fetchone()["c"],
            }

    def vacuum(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("VACUUM")
            conn.commit()
