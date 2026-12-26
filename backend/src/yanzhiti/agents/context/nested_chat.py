# -*- coding: utf-8 -*-
"""嵌套对话上下文隔离 —— 对标 AutoGen Nested Chat（§3-2 延伸项）。

AutoGen 的 Nested Chat：在团队/群聊内部，两个或多个 agent 可建立一个「私下」
的子对话，其上下文与主对话隔离，不会污染主会话历史。

本模块提供一个进程级的嵌套对话管理器，负责：

* 记录嵌套对话的父子关系（parent session -> child session）。
* 标记 child session 为「隔离」，其 workspace / 滚动上下文 / 记忆召回
  都不回写父会话。
* 默认关闭（仅当 ``YANZHITI_NESTED_CHAT_ENABLED`` 开启且调用方显式 open 时生效）。

本模块只负责「隔离边界的追踪与标记」，实际的上下文隔离由调用方在创建子
workspace / 子 react agent 时读取 :meth:`NestedChatManager.is_isolated` 并据此
决定是否挂载父会话的记忆/滚动上下文。
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from ...constant import EnvVarLoader

_ENABLED_ENV = "YANZHITI_NESTED_CHAT_ENABLED"


@dataclass
class NestedConversation:
    child_id: str
    parent_id: str
    participants: List[str] = field(default_factory=list)
    created_at: float = 0.0


class NestedChatManager:
    """进程级嵌套对话管理器。"""

    def __init__(self) -> None:
        self._by_child: Dict[str, NestedConversation] = {}
        self._by_parent: Dict[str, Set[str]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def is_enabled() -> bool:
        return EnvVarLoader.get_bool(_ENABLED_ENV, False)

    def open(
        self,
        parent_id: str,
        participants: List[str],
        child_id: Optional[str] = None,
    ) -> str:
        """开启一个嵌套（子）对话，返回 child session id。"""
        import time
        import uuid

        cid = child_id or f"nested-{uuid.uuid4().hex[:8]}"
        conv = NestedConversation(
            child_id=cid,
            parent_id=parent_id,
            participants=list(participants),
            created_at=time.time(),
        )
        with self._lock:
            self._by_child[cid] = conv
            self._by_parent.setdefault(parent_id, set()).add(cid)
        return cid

    def close(self, child_id: str) -> None:
        with self._lock:
            conv = self._by_child.pop(child_id, None)
            if conv is not None:
                sibs = self._by_parent.get(conv.parent_id)
                if sibs:
                    sibs.discard(child_id)
                    if not sibs:
                        self._by_parent.pop(conv.parent_id, None)

    def is_isolated(self, session_id: str) -> bool:
        """该 session 是否为一个隔离的嵌套子对话。"""
        if not session_id:
            return False
        with self._lock:
            return session_id in self._by_child

    def parent_of(self, session_id: str) -> Optional[str]:
        with self._lock:
            conv = self._by_child.get(session_id)
            return conv.parent_id if conv else None

    def children_of(self, parent_id: str) -> List[str]:
        with self._lock:
            return list(self._by_parent.get(parent_id, set()))

    def clear(self) -> None:
        with self._lock:
            self._by_child.clear()
            self._by_parent.clear()


# 进程级单例
_global = NestedChatManager()


def get_manager() -> NestedChatManager:
    return _global


__all__ = ["NestedChatManager", "NestedConversation", "get_manager"]
