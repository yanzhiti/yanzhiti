# -*- coding: utf-8 -*-
"""DecisionEventBus — 异步事件总线（借鉴 xingzierai-evoplatform decision_bus/events.py）。

负责将决策事件推送到前端（SSE）和日志系统。
支持：异步推送、有界历史、快照/回放、按类型/来源过滤查询。

用法::

    bus = DecisionEventBus()
    queue = bus.subscribe()
    await bus.emit("tool_call", {"name": "search"}, source="agent")

    # 消费者协程
    while True:
        event = await queue.get()
        print(event.to_dict())
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class DecisionEvent:
    """决策事件。"""

    event_type: str  # tool_call / veto_triggered / evolution_feedback / 自定义
    timestamp: float = field(default_factory=time.time)
    data: Any = None
    source: str = ""  # 哪个模块产生的

    def to_dict(self) -> dict:
        return {
            "event_type": self.event_type,
            "timestamp": self.timestamp,
            "source": self.source,
            "data": (
                self.data
                if isinstance(self.data, (str, int, float, bool, type(None)))
                else str(self.data)
            ),
        }


class DecisionEventBus:
    """决策事件总线 — 异步发布/订阅。

    设计原则：
    - 异步推送，不阻塞决策主流程。
    - 事件历史有界（deque，maxlen=1000）。
    - 支持快照 / 回放，便于调试与状态恢复。
    - 订阅者数量有上限保护（MAX_SUBSCRIBERS=100）。
    """

    MAX_SUBSCRIBERS = 100
    MAX_EVENT_HISTORY = 1000

    def __init__(self):
        self._subscribers: list[asyncio.Queue] = []
        self._event_history: deque[DecisionEvent] = deque(
            maxlen=self.MAX_EVENT_HISTORY
        )
        self._event_seq: int = 0

    async def emit(self, event_type: str, data: Any, source: str = "") -> None:
        """发射决策事件。"""
        self._event_seq += 1
        event = DecisionEvent(
            event_type=event_type,
            data=data,
            source=source,
        )

        # 记录历史（有界，deque 自动淘汰）
        self._event_history.append(event)

        # 推送给所有订阅者
        for queue in self._subscribers:
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning(
                    "DecisionEventBus: subscriber queue full, dropping event"
                )

        logger.debug(
            "DecisionEventBus: emitted [%s] from [%s]", event_type, source
        )

    def subscribe(self) -> asyncio.Queue:
        """订阅决策事件 — 返回一个 asyncio.Queue。"""
        if len(self._subscribers) >= self.MAX_SUBSCRIBERS:
            raise RuntimeError("DecisionEventBus: too many subscribers")
        queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.append(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        """取消订阅。"""
        if queue in self._subscribers:
            self._subscribers.remove(queue)

    def snapshot(self) -> dict:
        """创建所有事件的可序列化快照。"""
        return {
            "seq": self._event_seq,
            "events": [e.to_dict() for e in self._event_history],
            "subscriber_count": len(self._subscribers),
        }

    def replay(self, events: list[dict]) -> None:
        """从快照回放事件 — 恢复事件历史。"""
        for e_dict in events:
            event = DecisionEvent(
                event_type=e_dict.get("event_type", ""),
                timestamp=e_dict.get("timestamp", 0),
                data=e_dict.get("data"),
                source=e_dict.get("source", ""),
            )
            self._event_history.append(event)
        self._event_seq += len(events)

    def query(
        self, event_type: str = "", source: str = "", limit: int = 50
    ) -> list[dict]:
        """按类型和/或来源过滤查询事件。"""
        results = []
        for event in reversed(self._event_history):
            if event_type and event.event_type != event_type:
                continue
            if source and event.source != source:
                continue
            results.append(event.to_dict())
            if len(results) >= limit:
                break
        return results

    def get_recent_events(self, limit: int = 50) -> list[dict]:
        """获取最近的事件。"""
        events = list(self._event_history)[-limit:]
        return [e.to_dict() for e in events]


__all__ = ["DecisionEvent", "DecisionEventBus"]
