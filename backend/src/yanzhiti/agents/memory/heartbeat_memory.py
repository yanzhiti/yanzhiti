# -*- coding: utf-8 -*-
"""心跳记忆系统 - JSONL 持久化，跨会话记忆累积。

设计灵感来自 Autogenesis 的 HeartbeatMemorySystem 和 OpenClaw 的 SOUL.md/MEMORY.md 架构。

核心特性：
- JSONL 格式持久化记忆事件
- 跨会话记忆累积（每次加载历史记忆）
- 记忆压缩/摘要（防止无限增长）
- 四类记忆：observation, action, reflection, insight
- 与 MDRM 图记忆系统集成
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class MemoryEvent:
    """记忆事件"""

    event_type: str  # "observation", "action", "reflection", "insight"
    content: str
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    metadata: Dict[str, Any] = field(default_factory=dict)
    session_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """将事件转换为字典"""
        return {
            "event_type": self.event_type,
            "content": self.content,
            "timestamp": self.timestamp,
            "metadata": self.metadata,
            "session_id": self.session_id,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "MemoryEvent":
        """从字典创建事件"""
        return cls(
            event_type=data["event_type"],
            content=data["content"],
            timestamp=data.get("timestamp", datetime.now().isoformat()),
            metadata=data.get("metadata", {}),
            session_id=data.get("session_id"),
        )

    @property
    def timestamp_dt(self) -> datetime:
        """获取 datetime 对象形式的 timestamp"""
        try:
            return datetime.fromisoformat(self.timestamp)
        except (ValueError, TypeError):
            return datetime.now()


class HeartbeatMemory:
    """心跳记忆系统 - JSONL 持久化，跨会话记忆累积。

    设计灵感来自 Autogenesis 的 HeartbeatMemorySystem 和 OpenClaw 的 SOUL.md/MEMORY.md 架构。

    核心特性：
    - JSONL 格式持久化记忆事件
    - 跨会话记忆累积（每次加载历史记忆）
    - 记忆压缩/摘要（防止无限增长）
    - 四类记忆：observation, action, reflection, insight
    - 与 MDRM 图记忆系统集成
    """

    def __init__(
        self,
        storage_path: Optional[str] = None,
        max_events: int = 1000,
        compact_threshold: int = 800,
    ):
        self.storage_path = storage_path or os.path.expanduser(
            "~/.evoagent/heartbeat.jsonl"
        )
        self.max_events = max_events
        self.compact_threshold = compact_threshold
        self.events: List[MemoryEvent] = []
        self.session_id: Optional[str] = None
        self._ensure_storage_dir()
        self._load_events()

    def _ensure_storage_dir(self) -> None:
        """确保存储目录存在"""
        Path(self.storage_path).parent.mkdir(parents=True, exist_ok=True)

    def _load_events(self) -> None:
        """从 JSONL 文件加载历史记忆"""
        if not os.path.exists(self.storage_path):
            return
        with open(self.storage_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        data = json.loads(line)
                        self.events.append(MemoryEvent.from_dict(data))
                    except (json.JSONDecodeError, KeyError):
                        continue
        # 只保留最近 max_events 条
        if len(self.events) > self.max_events:
            self.events = self.events[-self.max_events:]

    def _save_event(self, event: MemoryEvent) -> None:
        """追加单个事件到 JSONL 文件"""
        with open(self.storage_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")

    def add(
        self,
        event_type: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEvent:
        """添加记忆事件"""
        event = MemoryEvent(
            event_type=event_type,
            content=content,
            metadata=metadata or {},
            session_id=self.session_id,
        )
        self.events.append(event)
        self._save_event(event)

        # 检查是否需要压缩
        if len(self.events) > self.compact_threshold:
            self._compact()

        return event

    def add_observation(
        self,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEvent:
        """添加观察记忆"""
        return self.add("observation", content, metadata)

    def add_action(
        self,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEvent:
        """添加动作记忆"""
        return self.add("action", content, metadata)

    def add_reflection(
        self,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEvent:
        """添加反思记忆"""
        return self.add("reflection", content, metadata)

    def add_insight(
        self,
        content: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> MemoryEvent:
        """添加洞察记忆"""
        return self.add("insight", content, metadata)

    def query(
        self,
        event_type: Optional[str] = None,
        limit: int = 50,
        session_id: Optional[str] = None,
    ) -> List[MemoryEvent]:
        """查询记忆事件"""
        results = self.events
        if event_type:
            results = [e for e in results if e.event_type == event_type]
        if session_id:
            results = [e for e in results if e.session_id == session_id]
        return results[-limit:]

    def get_insights(self, limit: int = 20) -> List[MemoryEvent]:
        """获取洞察记忆（最重要的记忆类型）"""
        return self.query(event_type="insight", limit=limit)

    def get_recent_failures(self, limit: int = 10) -> List[MemoryEvent]:
        """获取最近的失败记录"""
        reflections = self.query(event_type="reflection", limit=limit * 2)
        failures = [
            e
            for e in reflections
            if "失败" in e.content
            or "error" in e.content.lower()
            or "fail" in e.content.lower()
        ]
        return failures[-limit:]

    def update_context(self, session_id: str) -> Dict[str, Any]:
        """更新上下文，返回当前记忆状态用于注入到 Agent 系统提示"""
        self.session_id = session_id
        recent_events = self.query(limit=100)
        insights = self.get_insights(limit=10)
        recent_failures = self.get_recent_failures(limit=5)

        return {
            "session_id": session_id,
            "total_events": len(self.events),
            "recent_events": [e.to_dict() for e in recent_events],
            "insights": [e.to_dict() for e in insights],
            "recent_failures": [e.to_dict() for e in recent_failures],
        }

    def _compact(self) -> None:
        """压缩记忆：保留最近的洞察和失败记录，丢弃旧的观察和动作"""
        insights = self.query(event_type="insight", limit=50)
        reflections = self.query(event_type="reflection", limit=50)
        recent = self.events[-100:]  # 保留最近 100 条

        # 合并并去重
        seen_ids: set = set()
        compacted: List[MemoryEvent] = []
        for event in recent + insights + reflections:
            event_id = f"{event.timestamp}_{event.content[:50]}"
            if event_id not in seen_ids:
                seen_ids.add(event_id)
                compacted.append(event)

        # 按时间排序
        compacted.sort(key=lambda e: e.timestamp)

        # 只保留 max_events 条
        if len(compacted) > self.max_events:
            compacted = compacted[-self.max_events:]

        self.events = compacted

        # 重写 JSONL 文件
        self._rewrite_storage()

    def _rewrite_storage(self) -> None:
        """重写存储文件（用于压缩后）"""
        with open(self.storage_path, "w", encoding="utf-8") as f:
            for event in self.events:
                f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")

    def clear(self) -> None:
        """清空记忆"""
        self.events = []
        with open(self.storage_path, "w", encoding="utf-8"):
            pass  # 清空文件

    def get_stats(self) -> Dict[str, Any]:
        """获取记忆统计"""
        event_types: Dict[str, int] = {}
        for event in self.events:
            event_types[event.event_type] = (
                event_types.get(event.event_type, 0) + 1
            )

        return {
            "total_events": len(self.events),
            "event_types": event_types,
            "storage_size_bytes": (
                os.path.getsize(self.storage_path)
                if os.path.exists(self.storage_path)
                else 0
            ),
            "storage_path": self.storage_path,
        }
