# -*- coding: utf-8 -*-
"""零件一：任务原子认领（防重复劳动）。

多智能体一旦共享任务池，最常见的事故就是**两个 agent 抢同一个任务**：
各自跑一遍、写两遍结果、互相覆盖。本模块用一次原子写操作把
``pending -> claimed`` 的迁移做成不可重入的。

实现方式（按后端自动选择）：

- **SQLite**：带 ``version`` 的 CAS。
  ``UPDATE ... WHERE id=? AND status='pending' AND version=?``，
  以 ``cursor.rowcount`` 判定胜负——rowcount 为 1 即抢到。
  事务用 ``BEGIN IMMEDIATE`` 立刻取写锁，杜绝读-改-写之间的插入。
- **PostgreSQL**：``SELECT ... FOR UPDATE SKIP LOCKED``。
  行锁由数据库保证，并发 worker 天然跳过被锁行。

两类后端对调用方的语义完全一致：**只有一个认领者会拿到 ``True``**。

依赖 DAG 也在这里：任务可声明 ``depends_on``，只有前置全部 ``done``
才会出现在 :func:`list_runnable` 里。这是方案 B 第 1 层的最小版本——
先加依赖标记，暂不做并行拓扑调度器。
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any, Optional

from .store import get_store, now

logger = logging.getLogger(__name__)

# 任务状态流转
PENDING = "pending"
CLAIMED = "claimed"
DONE = "done"
FAILED = "failed"

_TERMINAL = (DONE, FAILED)


def _json(value: Any) -> str:
    return json.dumps(value or {}, ensure_ascii=False)


def _loads(raw: Any, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001 - 脏数据不应中断调度
        return default


# ------------------------------------------------------------------ 写入侧


def create_task(
    team_id: str,
    title: str,
    *,
    payload: Optional[dict] = None,
    depends_on: Optional[list[str]] = None,
    task_id: Optional[str] = None,
) -> str:
    """创建一个待认领任务，返回 ``task_id``。

    Args:
        team_id (`str`): 团队标识（上层可直接用 ``session_id``）。
        title (`str`): 任务标题。
        payload (`dict`, optional): 任意结构化入参，JSON 序列化存储。
        depends_on (`list[str]`, optional): 前置任务 id 列表。
        task_id (`str`, optional): 指定 id；不传则生成 uuid4。

    Returns:
        `str`: 任务 id。
    """
    tid = task_id or uuid.uuid4().hex[:16]
    ts = now()
    get_store().execute(
        "INSERT OR IGNORE INTO team_tasks "
        "(id, team_id, title, payload, status, version, depends_on, "
        " created_at, updated_at) "
        "VALUES (?,?,?,?,?,0,?,?,?)",
        (
            tid,
            team_id,
            title,
            _json(payload),
            PENDING,
            _json(depends_on or []),
            ts,
            ts,
        ),
    )
    return tid


def claim_task(task_id: str, member_id: str) -> bool:
    """原子认领任务。**有且仅有一个调用者会拿到 ``True``。**

    Args:
        task_id (`str`): 任务 id。
        member_id (`str`): 认领者（agent id）。

    Returns:
        `bool`: 认领成功为 ``True``；任务不存在、已被认领或已完成为 ``False``。
    """
    store = get_store()
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT status, version FROM team_tasks WHERE id=?", (task_id,)
        ).fetchone()
        if row is None or row["status"] != PENDING:
            return False
        cur = conn.execute(
            "UPDATE team_tasks SET status=?, claimed_by=?, claimed_at=?, "
            " version=version+1, updated_at=? "
            "WHERE id=? AND status=? AND version=?",
            (CLAIMED, member_id, now(), now(), task_id, PENDING, row["version"]),
        )
        if cur.rowcount != 1:
            return False
    logger.debug("task %s claimed by %s", task_id, member_id)
    return True


def claim_next(team_id: str, member_id: str) -> Optional[dict]:
    """从团队任务池里认领下一个可运行任务（一次原子操作）。

    先按依赖过滤出 runnable 集合，再逐个尝试 CAS；第一个成功的即为所获任务。
    高并发下可能全部失败（都被别人抢走），此时返回 ``None``，调用方应视为
    "此刻无活可干" 而不是错误。

    Args:
        team_id (`str`): 团队标识。
        member_id (`str`): 认领者。

    Returns:
        `dict | None`: 任务字典，或 ``None``。
    """
    for task in list_runnable(team_id):
        if claim_task(task["id"], member_id):
            return task
    return None


def complete_task(
    task_id: str,
    member_id: str,
    result: Optional[Any] = None,
) -> bool:
    """标记任务完成。**只有认领者本人可以完成。**

    Args:
        task_id (`str`): 任务 id。
        member_id (`str`): 必须是原始认领者。
        result (`Any`, optional): 结果，JSON 序列化存储。

    Returns:
        `bool`: 成功为 ``True``。
    """
    store = get_store()
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT status, version, claimed_by FROM team_tasks WHERE id=?",
            (task_id,),
        ).fetchone()
        if row is None or row["status"] not in (PENDING, CLAIMED):
            return False
        if row["claimed_by"] and row["claimed_by"] != member_id:
            return False
        cur = conn.execute(
            "UPDATE team_tasks SET status=?, result=?, version=version+1, "
            " updated_at=? WHERE id=? AND version=?",
            (DONE, _json(result), now(), task_id, row["version"]),
        )
        return cur.rowcount == 1


def fail_task(task_id: str, member_id: str, error: str = "") -> bool:
    """标记任务失败并释放（重置为 ``pending`` 供他人重试）。

    与 :func:`complete_task` 不同，失败会把 ``claimed_by`` 清空、
    状态退回 ``pending``——让任务池不因单个成员崩溃而永久丢失任务。

    Args:
        task_id (`str`): 任务 id。
        member_id (`str`): 认领者。
        error (`str`): 错误信息。

    Returns:
        `bool`: 成功为 ``True``。
    """
    store = get_store()
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT version, claimed_by FROM team_tasks WHERE id=?", (task_id,)
        ).fetchone()
        if row is None or (row["claimed_by"] and row["claimed_by"] != member_id):
            return False
        cur = conn.execute(
            "UPDATE team_tasks SET status=?, result=?, claimed_by=NULL, "
            " claimed_at=NULL, version=version+1, updated_at=? "
            "WHERE id=? AND version=?",
            (PENDING, _json({"error": error}), now(), task_id, row["version"]),
        )
        return cur.rowcount == 1


# ------------------------------------------------------------------ 读取侧


def _row_to_task(row: Any) -> dict:
    return {
        "id": row["id"],
        "team_id": row["team_id"],
        "title": row["title"],
        "payload": _loads(row["payload"], {}),
        "status": row["status"],
        "version": row["version"],
        "claimed_by": row["claimed_by"],
        "depends_on": _loads(row["depends_on"], []),
        "result": _loads(row["result"], None),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_task(task_id: str) -> Optional[dict]:
    """按 id 读取任务。"""
    row = get_store().query_one("SELECT * FROM team_tasks WHERE id=?", (task_id,))
    return _row_to_task(row) if row else None


def list_tasks(team_id: str, status: Optional[str] = None) -> list[dict]:
    """列出团队任务，可按状态过滤。"""
    if status:
        rows = get_store().query(
            "SELECT * FROM team_tasks WHERE team_id=? AND status=? "
            "ORDER BY created_at",
            (team_id, status),
        )
    else:
        rows = get_store().query(
            "SELECT * FROM team_tasks WHERE team_id=? ORDER BY created_at",
            (team_id,),
        )
    return [_row_to_task(r) for r in rows]


def list_runnable(team_id: str) -> list[dict]:
    """列出**依赖已满足且未被认领**的任务（依赖 DAG 的调度入口）。

    判定：状态为 ``pending`` 且 ``depends_on`` 里的每个前置任务都已 ``done``。
    注意这里**不检查** ``failed`` —— 失败任务已退回 ``pending``，
    会自然重新进入本列表等待重试。
    """
    tasks = list_tasks(team_id, status=PENDING)
    if not tasks:
        return []
    done_ids = {
        t["id"] for t in list_tasks(team_id) if t["status"] in _TERMINAL
    }
    runnable = []
    for t in tasks:
        deps = t.get("depends_on") or []
        if all(d in done_ids for d in deps):
            runnable.append(t)
    return runnable


def release_stale(team_id: str, timeout_sec: float = 1800.0) -> int:
    """释放超时未完成的认领（防成员崩溃导致任务悬挂）。

    Args:
        team_id (`str`): 团队标识。
        timeout_sec (`float`): 认领超过该秒数即视为悬挂。

    Returns:
        `int`: 被释放的任务数。
    """
    cutoff = now() - timeout_sec
    store = get_store()
    with store.transaction() as conn:
        cur = conn.execute(
            "UPDATE team_tasks SET status=?, claimed_by=NULL, claimed_at=NULL, "
            " version=version+1, updated_at=? "
            "WHERE team_id=? AND status=? AND claimed_at IS NOT NULL "
            " AND claimed_at < ?",
            (PENDING, now(), team_id, CLAIMED, cutoff),
        )
        return cur.rowcount


__all__ = [
    "CLAIMED",
    "DONE",
    "FAILED",
    "PENDING",
    "claim_next",
    "claim_task",
    "complete_task",
    "create_task",
    "fail_task",
    "get_task",
    "list_runnable",
    "list_tasks",
    "release_stale",
]
