# -*- coding: utf-8 -*-
"""SQLite-backed code graph store for CodeReview Graphs.

Local-first, single-file SQLite database (``~/.yanzhiti/code_graph.db``,
or a per-project db).  Stores three kinds of records:

* ``files``      — file path + content hash, used for incremental parsing.
* ``symbols``    — functions / classes / methods with location + kind.
* ``edges``      — call / import / inherit / test references between symbols.

Storage pattern follows :mod:`yanzhiti.governance.audit`: a single
connection guarded by a ``threading.Lock``, WAL mode for concurrent reads.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..constant import WORKING_DIR

_logger = logging.getLogger(__name__)

_SCHEMA = """\
CREATE TABLE IF NOT EXISTS files (
    path          TEXT PRIMARY KEY,
    content_hash  TEXT NOT NULL,
    language      TEXT NOT NULL,
    parsed_at     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS symbols (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    kind          TEXT NOT NULL,
    file          TEXT NOT NULL,
    start_line    INTEGER NOT NULL,
    end_line      INTEGER NOT NULL,
    signature     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file);
CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
CREATE TABLE IF NOT EXISTS edges (
    src           TEXT NOT NULL,
    dst           TEXT NOT NULL,
    kind          TEXT NOT NULL,
    PRIMARY KEY (src, dst, kind)
);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
"""


@dataclass
class Symbol:
    """A code symbol (function / class / method)."""

    id: str
    name: str
    kind: str  # "function" | "class" | "method"
    file: str
    start_line: int
    end_line: int
    signature: str = ""


@dataclass
class Edge:
    """A directed relation between two symbols."""

    src: str
    dst: str
    kind: str  # "call" | "import" | "inherit" | "test"


@dataclass
class CodeGraph:
    """In-memory snapshot of a parsed graph (used by analysis)."""

    symbols: dict[str, Symbol] = field(default_factory=dict)
    edges: list[Edge] = field(default_factory=list)

    def outgoing(self, sid: str) -> list[Edge]:
        return [e for e in self.edges if e.src == sid]

    def incoming(self, sid: str) -> list[Edge]:
        return [e for e in self.edges if e.dst == sid]


class GraphStore:
    """SQLite-backed code graph store, global singleton per db path."""

    _instance: Optional[GraphStore] = None
    _lock = threading.Lock()

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            db_path = Path(WORKING_DIR) / "code_graph.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=OFF")
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
        self._write_lock = threading.Lock()

    @classmethod
    def get_instance(cls, db_path: Optional[Path] = None) -> GraphStore:
        if cls._instance is None:
            cls._instance = cls(db_path)
        return cls._instance

    # ------------------------------------------------------------------
    # Incremental parsing support
    # ------------------------------------------------------------------

    def get_file_hash(self, path: str) -> Optional[str]:
        cur = self._conn.execute(
            "SELECT content_hash FROM files WHERE path = ?", (path,)
        )
        row = cur.fetchone()
        return row["content_hash"] if row else None

    def upsert_file(self, path: str, content_hash: str, language: str) -> None:
        from time import time

        with self._write_lock:
            self._conn.execute(
                "INSERT INTO files(path, content_hash, language, parsed_at) "
                "VALUES(?,?,?,?) "
                "ON CONFLICT(path) DO UPDATE SET "
                "content_hash=excluded.content_hash, "
                "language=excluded.language, "
                "parsed_at=excluded.parsed_at",
                (path, content_hash, language, int(time())),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Symbol / edge writes
    # ------------------------------------------------------------------

    def replace_symbols_for_file(self, file: str, symbols: list[Symbol]) -> None:
        """Replace all symbols + their edges for a file (used on re-parse)."""
        with self._write_lock:
            self._conn.execute("DELETE FROM symbols WHERE file = ?", (file,))
            self._conn.execute("DELETE FROM edges WHERE src IN ("
                               "SELECT id FROM symbols WHERE file = ?)", (file,))
            for s in symbols:
                self._conn.execute(
                    "INSERT OR REPLACE INTO symbols"
                    "(id,name,kind,file,start_line,end_line,signature) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (s.id, s.name, s.kind, s.file,
                     s.start_line, s.end_line, s.signature),
                )
            self._conn.commit()

    def add_edges(self, edges: list[Edge]) -> None:
        with self._write_lock:
            self._conn.executemany(
                "INSERT OR IGNORE INTO edges(src, dst, kind) VALUES(?,?,?)",
                [(e.src, e.dst, e.kind) for e in edges],
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def load_full(self) -> CodeGraph:
        """Load the entire graph into memory (for impact analysis)."""
        g = CodeGraph()
        for row in self._conn.execute(
            "SELECT id,name,kind,file,start_line,end_line,signature "
            "FROM symbols"
        ):
            g.symbols[row["id"]] = Symbol(
                id=row["id"],
                name=row["name"],
                kind=row["kind"],
                file=row["file"],
                start_line=row["start_line"],
                end_line=row["end_line"],
                signature=row["signature"],
            )
        for row in self._conn.execute("SELECT src,dst,kind FROM edges"):
            g.edges.append(Edge(src=row["src"], dst=row["dst"], kind=row["kind"]))
        return g

    def symbols_in_file(self, file: str) -> list[Symbol]:
        rows = self._conn.execute(
            "SELECT id,name,kind,file,start_line,end_line,signature "
            "FROM symbols WHERE file = ?",
            (file,),
        )
        return [
            Symbol(
                id=r["id"], name=r["name"], kind=r["kind"], file=r["file"],
                start_line=r["start_line"], end_line=r["end_line"],
                signature=r["signature"],
            )
            for r in rows
        ]

    def symbol_by_id(self, sid: str) -> Optional[Symbol]:
        row = self._conn.execute(
            "SELECT id,name,kind,file,start_line,end_line,signature "
            "FROM symbols WHERE id = ?",
            (sid,),
        ).fetchone()
        if not row:
            return None
        return Symbol(
            id=row["id"], name=row["name"], kind=row["kind"], file=row["file"],
            start_line=row["start_line"], end_line=row["end_line"],
            signature=row["signature"],
        )

    def close(self) -> None:
        self._conn.close()
