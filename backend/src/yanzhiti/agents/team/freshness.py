# -*- coding: utf-8 -*-
"""零件二：seen-cursor freshness gate（拦截陈旧回复）。

多智能体写乱同一会话的典型成因，不是"写冲突"，而是**读陈旧**：

    A 读到 seq=5 的上下文 → 开始思考（耗时数十秒）
    期间 B、C 各发了一条消息 → 现在 seq=7
    A 拿着基于 seq=5 的结论写回 → 覆盖了 B、C 的进展

数据库层面没有任何冲突（A 只是 append），但语义上 A 的这段话
已经建立在过期前提上。这类"静默污染"比并发写难查得多。

本模块用**单调游标**在协议层解决：

- 每条团队消息分配团队内单调递增的 ``seq``（唯一索引保证不重复）
- 每个成员维护 ``last_seen`` 游标
- 成员产出结论时，必须携带"我所基于的 seq"；
  写入时若 ``seen_seq != current_seq``，判定为陈旧，**拒绝并回推新消息**

被拒绝不是错误，而是让 agent 重新读一遍再答——这正是期望行为。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from .store import get_store, now

logger = logging.getLogger(__name__)


class StaleWriteError(Exception):
    """基于陈旧上下文的写入被拒绝。

    调用方应捕获此异常，重新拉取最新消息后重试，
    而不是把它当作失败上报给用户。
    """

    def __init__(self, seen_seq: int, current_seq: int, missed: list[dict]) -> None:
        self.seen_seq = seen_seq
        self.current_seq = current_seq
        self.missed = missed
        super().__init__(
            f"stale write: reply based on seq={seen_seq} but team is at "
            f"seq={current_seq} ({len(missed)} message(s) missed)"
        )


# ------------------------------------------------------------------ 游标


def current_seq(team_id: str) -> int:
    """团队当前最新游标（无消息时为 0）。"""
    row = get_store().query_one(
        "SELECT MAX(seq) AS m FROM team_messages WHERE team_id=?", (team_id,)
    )
    return int(row["m"]) if row and row["m"] is not None else 0


def get_cursor(team_id: str, member_id: str) -> int:
    """读取成员的已读游标。"""
    row = get_store().query_one(
        "SELECT last_seen FROM team_cursors WHERE team_id=? AND member_id=?",
        (team_id, member_id),
    )
    return int(row["last_seen"]) if row else 0


def mark_seen(team_id: str, member_id: str, seq: Optional[int] = None) -> int:
    """更新成员的已读游标，返回更新后的值。

    Args:
        team_id (`str`): 团队标识。
        member_id (`str`): 成员标识。
        seq (`int`, optional): 指定游标；不传则同步到当前最新。

    Returns:
        `int`: 更新后的游标值。
    """
    target = current_seq(team_id) if seq is None else int(seq)
    get_store().execute(
        "INSERT INTO team_cursors (team_id, member_id, last_seen, updated_at) "
        "VALUES (?,?,?,?) "
        "ON CONFLICT(team_id, member_id) DO UPDATE SET "
        " last_seen=excluded.last_seen, updated_at=excluded.updated_at",
        (team_id, member_id, target, now()),
    )
    return target


# ------------------------------------------------------------------ 消息


def post_message(
    team_id: str,
    sender: str,
    content: str,
    *,
    recipient: Optional[str] = None,
    meta: Optional[dict] = None,
) -> dict:
    """向团队（或指定成员）投递一条消息，返回带 ``seq`` 的消息体。

    ``seq`` 在事务内取 ``MAX(seq)+1``，配合 ``(team_id, seq)`` 唯一索引
    保证并发下不会撞号。

    Args:
        team_id (`str`): 团队标识。
        sender (`str`): 发送者。
        content (`str`): 消息内容。
        recipient (`str`, optional): 指定接收者；``None`` 表示广播。
        meta (`dict`, optional): 附加元数据。

    Returns:
        `dict`: 消息字典。
    """
    store = get_store()
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT MAX(seq) AS m FROM team_messages WHERE team_id=?", (team_id,)
        ).fetchone()
        seq = (int(row["m"]) if row and row["m"] is not None else 0) + 1
        ts = now()
        body = content
        if meta:
            body = json.dumps({"text": content, "meta": meta}, ensure_ascii=False)
        conn.execute(
            "INSERT INTO team_messages "
            "(team_id, seq, sender, recipient, content, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (team_id, seq, sender, recipient, body, ts),
        )
    # 发送者天然已读到自己发的这条
    mark_seen(team_id, sender, seq)
    return {
        "seq": seq,
        "team_id": team_id,
        "sender": sender,
        "recipient": recipient,
        "content": content,
        "meta": meta or {},
        "created_at": ts,
    }


def fetch_since(team_id: str, since_seq: int) -> list[dict]:
    """拉取游标之后的全部新消息（供被拒绝方重读）。"""
    rows = get_store().query(
        "SELECT * FROM team_messages WHERE team_id=? AND seq>? ORDER BY seq",
        (team_id, since_seq),
    )
    return [_to_msg(r) for r in rows]


def _to_msg(row: Any) -> dict:
    raw = row["content"]
    text, meta = raw, {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict) and "text" in parsed:
            text = parsed["text"]
            meta = parsed.get("meta") or {}
    except Exception:  # noqa: BLE001 - 非 JSON 即纯文本
        pass
    return {
        "seq": row["seq"],
        "sender": row["sender"],
        "recipient": row["recipient"],
        "content": text,
        "meta": meta,
        "created_at": row["created_at"],
    }


# ------------------------------------------------------------------ 闸门


def is_fresh(team_id: str, seen_seq: int) -> bool:
    """判断 ``seen_seq`` 是否仍是最新（未被他人抢先推进）。"""
    return int(seen_seq) >= current_seq(team_id)


def assert_fresh(team_id: str, member_id: str, seen_seq: int) -> None:
    """写入前闸门：不带新消息则通过，带则抛 :class:`StaleWriteError`。

    Args:
        team_id (`str`): 团队标识。
        member_id (`str`): 写入者。
        seen_seq (`int`): 该结论所基于的游标。

    Raises:
        `StaleWriteError`: 已有新消息，本次写入被判定为陈旧。
    """
    latest = current_seq(team_id)
    if int(seen_seq) < latest:
        missed = fetch_since(team_id, int(seen_seq))
        raise StaleWriteError(int(seen_seq), latest, missed)
    # 通过 → 顺带把游标推进到最新
    mark_seen(team_id, member_id, latest)


def guarded_post(
    team_id: str,
    sender: str,
    content: str,
    seen_seq: int,
    *,
    recipient: Optional[str] = None,
    meta: Optional[dict] = None,
) -> dict:
    """带新鲜度检查的投递：陈旧则抛异常，否则写入并返回消息体。

    这是给 agent 主流程用的推荐入口——把"检查 + 写入"合成一步，
    避免调用方忘记检查而绕过闸门。
    """
    assert_fresh(team_id, sender, seen_seq)
    return post_message(
        team_id, sender, content, recipient=recipient, meta=meta
    )


__all__ = [
    "StaleWriteError",
    "assert_fresh",
    "current_seq",
    "fetch_since",
    "get_cursor",
    "guarded_post",
    "is_fresh",
    "mark_seen",
    "post_message",
]
