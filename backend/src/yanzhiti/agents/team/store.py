# -*- coding: utf-8 -*-
"""多智能体协同的统一持久化层。

为「多智能体协同交付」的四个零件提供共享存储：

- :mod:`claim`       —— 任务原子认领（``team_tasks``）
- :mod:`freshness`   —— seen-cursor 新鲜度闸门（``team_messages`` / ``team_cursors``）
- :mod:`cost_ledger` —— 成本账本（``llm_calls``）
- :mod:`attribution` —— per-role 结果归因（``attributions`` / ``playbooks``）

设计约束（沿用 ``team_evo_graph`` 的既有约定）：

- **零第三方依赖**：只用标准库 ``sqlite3``，数据目录默认 ``~/.yanzhiti/team/``。
- **WAL 模式**：读写并发不互相阻塞，这是原子认领能成立的前提。
- **默认关闭**：全部能力由 :func:`enabled` 控制，未开启时调用方应走原有路径。

PostgreSQL 场景（``YANZHITI_TEAM_DSN`` 形如 ``postgresql://...``）下，
认领走 ``SELECT ... FOR UPDATE SKIP LOCKED``；SQLite 下退化为
**带版本号的 CAS**（compare-and-swap），语义等价。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_DB_DIR_ENV = "YANZHITI_TEAM_DB_DIR"
_DSN_ENV = "YANZHITI_TEAM_DSN"
_ENABLE_ENV = "YANZHITI_TEAM_COLLAB_ENABLED"


def enabled() -> bool:
    """团队协同能力总开关（默认关闭，避免影响既有行为）。"""
    return os.environ.get(_ENABLE_ENV, "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def dsn() -> Optional[str]:
    """返回 PostgreSQL DSN；未配置则返回 ``None``（走 SQLite）。"""
    value = os.environ.get(_DSN_ENV, "").strip()
    return value or None


def db_path() -> Path:
    """SQLite 数据文件路径。"""
    raw = os.environ.get(_DB_DIR_ENV, "").strip()
    base = Path(raw) if raw else Path.home() / ".yanzhiti" / "team"
    base.mkdir(parents=True, exist_ok=True)
    return base / "collab.db"


SCHEMA_SQL = """
-- 团队任务：status 流转 pending -> claimed -> done / failed
CREATE TABLE IF NOT EXISTS team_tasks (
    id           TEXT PRIMARY KEY,
    team_id      TEXT NOT NULL,
    title        TEXT NOT NULL,
    payload      TEXT DEFAULT '{}',
    status       TEXT NOT NULL DEFAULT 'pending',
    version      INTEGER NOT NULL DEFAULT 0,
    claimed_by   TEXT,
    claimed_at   REAL,
    depends_on   TEXT DEFAULT '[]',
    result       TEXT,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_team_status
    ON team_tasks(team_id, status);

-- 团队消息：seq 为团队内单调递增游标
CREATE TABLE IF NOT EXISTS team_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id    TEXT NOT NULL,
    seq        INTEGER NOT NULL,
    sender     TEXT NOT NULL,
    recipient  TEXT,
    content    TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_team_seq
    ON team_messages(team_id, seq);

-- 成员已读游标：freshness gate 的判据
CREATE TABLE IF NOT EXISTS team_cursors (
    team_id     TEXT NOT NULL,
    member_id   TEXT NOT NULL,
    last_seen   INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL,
    PRIMARY KEY (team_id, member_id)
);

-- 成本账本：统一记录每次 LLM 调用
CREATE TABLE IF NOT EXISTS llm_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id     TEXT,
    member_id   TEXT NOT NULL,
    session_id  TEXT,
    model       TEXT NOT NULL,
    tokens_in   INTEGER NOT NULL DEFAULT 0,
    tokens_out  INTEGER NOT NULL DEFAULT 0,
    cost        REAL NOT NULL DEFAULT 0.0,
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calls_team ON llm_calls(team_id);
CREATE INDEX IF NOT EXISTS idx_calls_member ON llm_calls(member_id);

-- per-role 归因：一条反馈只落到相关成员
CREATE TABLE IF NOT EXISTS attributions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    team_id     TEXT NOT NULL,
    task_id     TEXT,
    member_id   TEXT NOT NULL,
    weight      REAL NOT NULL DEFAULT 1.0,
    score       REAL NOT NULL,
    feedback    TEXT,
    rationale   TEXT DEFAULT '',
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_attr_member ON attributions(member_id);

-- 共享 playbook：反复出现的 lesson 提升为团队资产
CREATE TABLE IF NOT EXISTS playbooks (
    id           TEXT PRIMARY KEY,
    scope        TEXT NOT NULL,
    title        TEXT NOT NULL,
    content      TEXT NOT NULL,
    hit_count    INTEGER NOT NULL DEFAULT 1,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_playbooks_scope ON playbooks(scope);
"""

_pg_schema_ran = False
_pg_lock = threading.Lock()


class Store:
    """SQLite 存储句柄（线程安全，WAL 模式）。"""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path or db_path()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self._path),
            timeout=30.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA busy_timeout=30000")
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._conn.commit()

    # ------------------------------------------------------------ 事务工具

    def transaction(self):
        """显式事务上下文：认领等 CAS 操作必须包在事务里。

        SQLite 下用 ``BEGIN IMMEDIATE`` 立刻取写锁，避免
        "读-改-写" 之间被其他连接插入（这是 CAS 正确性的关键）。
        """
        conn = self._conn
        lock = self._lock

        class _Tx:
            def __enter__(self):
                lock.acquire()
                conn.execute("BEGIN IMMEDIATE")
                return conn

            def __exit__(self, exc_type, exc, tb):
                try:
                    if exc_type is None:
                        conn.commit()
                    else:
                        conn.rollback()
                finally:
                    lock.release()
                return False

        return _Tx()

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        """在非显式事务下执行单条写操作（自动提交）。"""
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        """执行查询并返回全部行。"""
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        """执行查询并返回首行（不存在则 ``None``）。"""
        with self._lock:
            return self._conn.execute(sql, params).fetchone()

    def close(self) -> None:
        try:
            with self._lock:
                self._conn.close()
        except Exception:  # noqa: BLE001 - 关闭失败无需向上传播
            pass


_store: Optional[Store] = None
_store_lock = threading.Lock()


def get_store() -> Store:
    """进程级单例存储。"""
    global _store  # noqa: PLW0603
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = Store()
    return _store


def now() -> float:
    """统一时间源，便于测试打桩。"""
    return time.time()


__all__ = [
    "Store",
    "SCHEMA_SQL",
    "db_path",
    "dsn",
    "enabled",
    "get_store",
    "now",
]
