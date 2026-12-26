"""RSI 进化事件流模块 — SSE 事件源。

为前端提供实时 RSI 进化事件推送，替代轮询。
事件类型覆盖 RSI 循环的每个阶段转换和关键操作点。

用法:
    bus = get_event_bus()
    emit(RSIEventType.PHASE_CHANGE, round=42, old_phase="idle", new_phase="observing")
    # SSE 端点订阅: /rsi/events → subscribe_events()
"""

from __future__ import annotations

import asyncio
import enum
import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional, Set

logger = logging.getLogger("yzt.engine.rsi_events")


# ---------------------------------------------------------------------------
# 事件类型枚举
# ---------------------------------------------------------------------------
class RSIEventType(str, enum.Enum):
    """RSI 事件类型。"""

    PHASE_CHANGE = "phase_changed"
    STARTED = "started"
    STOPPED = "stopped"
    HALTED = "halted"
    HUMAN_REVIEW = "human_review"
    BUDGET_WARNING = "budget_warning"
    ADOPTION = "adopted"
    SATURATION = "saturation_detected"
    CYCLE_ERROR = "error"
    CYCLE_COMPLETE = "round_complete"
    INVARIANT_VIOLATION = "invariant_violation"
    AGENT_REFACTOR = "agent_refactor"
    # SSE 补充事件类型
    OBSERVATION_MADE = "observation_made"
    REFLECTION_DONE = "reflection_done"
    PROPOSAL_GENERATED = "proposal_generated"
    VALIDATION_RESULT = "validation_result"
    CHECKPOINT_SAVED = "checkpoint_saved"
    CIRCUIT_BREAKER_TRIGGERED = "circuit_breaker_triggered"
    DIRECTION_CHANGED = "direction_changed"


# SSE 事件类型集合（用于前端订阅过滤）
SSE_EVENT_TYPES: Set[str] = {e.value for e in RSIEventType}


# ---------------------------------------------------------------------------
# RSIEvent 数据类
# ---------------------------------------------------------------------------
@dataclass
class RSIEvent:
    """RSI 进化事件。"""

    event_type: str  # phase_changed | observation_made | ...
    phase: str = ""
    round: int = 0
    timestamp: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)
    event_id: str = ""

    def __post_init__(self) -> None:
        if not self.timestamp:
            self.timestamp = _utc_now_iso()
        if not self.event_id:
            self.event_id = uuid.uuid4().hex[:12]

    def to_sse(self) -> str:
        """格式化为 SSE data 行。"""
        payload = asdict(self)
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def to_sse_line(self) -> str:
        """格式化为 SSE 事件行（兼容旧端点）。"""
        payload = asdict(self)
        return f"event: rsi_event\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


# ---------------------------------------------------------------------------
# RSIEventBus — 事件总线（发布/订阅）
# ---------------------------------------------------------------------------
class RSIEventBus:
    """进程内 RSI 事件总线，支持多订阅者。

    使用 asyncio.Queue 实现扇出：每个订阅者获得独立队列，
    避免慢消费者阻塞其他订阅者。
    """

    def __init__(self, max_queue_size: int = 200) -> None:
        self._subscribers: Dict[str, asyncio.Queue[RSIEvent]] = {}
        self._max_queue_size = max_queue_size
        self._history: List[RSIEvent] = []
        self._history_max = 100  # 保留最近 100 条事件供新订阅者回放
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # -- 发布 --

    def emit_event(self, event: RSIEvent) -> None:
        """发布事件到所有订阅者（非阻塞）。"""
        if event.event_type not in SSE_EVENT_TYPES and event.event_type != "heartbeat":
            logger.debug("未知事件类型: %s", event.event_type)
        # 记录历史
        self._history.append(event)
        if len(self._history) > self._history_max:
            self._history = self._history[-self._history_max:]
        # 扇出到所有订阅者
        dead_subs: List[str] = []
        for sub_id, queue in self._subscribers.items():
            try:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                queue.put_nowait(event)
            except Exception:
                dead_subs.append(sub_id)
        for sub_id in dead_subs:
            self._subscribers.pop(sub_id, None)

    # -- 订阅 --

    def subscribe(self, replay: int = 20) -> AsyncIterator[RSIEvent]:
        """创建新订阅者，返回异步迭代器。

        也支持旧端点调用 bus.subscribe() 返回 (sub_id, queue)。
        当调用方需要 (sub_id, queue) 元组时，使用 subscribe_queue()。

        Args:
            replay: 回放最近 N 条历史事件（默认 20）
        """
        # 兼容旧端点：返回 (sub_id, queue) 元组
        return self.subscribe_queue(replay=replay)

    def unsubscribe(self, sub_id: str) -> None:
        self._subscribers.pop(sub_id, None)

    def subscribe_queue(self, replay: int = 20) -> tuple[str, asyncio.Queue[RSIEvent]]:
        """创建新订阅者，返回 (sub_id, queue) 元组（兼容旧 SSE 端点）。"""
        sub_id = uuid.uuid4().hex[:8]
        queue: asyncio.Queue[RSIEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers[sub_id] = queue
        for evt in self._history[-replay:]:
            try:
                queue.put_nowait(evt)
            except asyncio.QueueFull:
                break
        return sub_id, queue

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """绑定事件循环（兼容旧 SSE 端点）。"""
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    # -- 便捷 emit 方法 --

    def emit_phase_change(self, phase: str, round_num: int, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.PHASE_CHANGE.value,
            phase=phase, round=round_num, detail=detail,
        ))

    def emit_observation(self, round_num: int, count: int, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.OBSERVATION_MADE.value,
            phase="observing", round=round_num,
            detail={"count": count, **detail},
        ))

    def emit_reflection(self, round_num: int, weaknesses: int, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.REFLECTION_DONE.value,
            phase="reflecting", round=round_num,
            detail={"weaknesses": weaknesses, **detail},
        ))

    def emit_proposal(self, round_num: int, proposals: int, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.PROPOSAL_GENERATED.value,
            phase="proposing", round=round_num,
            detail={"proposals": proposals, **detail},
        ))

    def emit_validation(self, round_num: int, passed: bool, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.VALIDATION_RESULT.value,
            phase="validating", round=round_num,
            detail={"passed": passed, **detail},
        ))

    def emit_adopted(self, round_num: int, adopted: int, improvement: float, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.ADOPTION.value,
            phase="adopting", round=round_num,
            detail={"adopted": adopted, "improvement": improvement, **detail},
        ))

    def emit_round_complete(self, round_num: int, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.CYCLE_COMPLETE.value,
            phase="completed", round=round_num, detail=detail,
        ))

    def emit_error(self, round_num: int, error: str, **detail: Any) -> None:
        self.emit_event(RSIEvent(
            event_type=RSIEventType.CYCLE_ERROR.value,
            phase="error", round=round_num,
            detail={"error": error, **detail},
        ))


# ---------------------------------------------------------------------------
# 订阅迭代器
# ---------------------------------------------------------------------------
class _SubscriptionIterator:
    """异步迭代器，从 RSIEventBus 队列消费事件。"""

    def __init__(self, bus: RSIEventBus, sub_id: str, queue: asyncio.Queue[RSIEvent]) -> None:
        self._bus = bus
        self._sub_id = sub_id
        self._queue = queue

    def __aiter__(self) -> _SubscriptionIterator:
        return self

    async def __anext__(self) -> RSIEvent:
        try:
            return await asyncio.wait_for(self._queue.get(), timeout=60.0)
        except asyncio.TimeoutError:
            return RSIEvent(event_type="heartbeat", phase="", round=0)

    def close(self) -> None:
        self._bus.unsubscribe(self._sub_id)


# ---------------------------------------------------------------------------
# 全局单例 + 便捷函数
# ---------------------------------------------------------------------------
_global_bus: Optional[RSIEventBus] = None


def get_event_bus() -> RSIEventBus:
    """获取全局 RSI 事件总线单例。"""
    global _global_bus
    if _global_bus is None:
        _global_bus = RSIEventBus()
    return _global_bus


def reset_event_bus() -> None:
    """重置全局事件总线（测试用）。"""
    global _global_bus
    _global_bus = None


def emit(event_type: RSIEventType, **kwargs: Any) -> None:
    """便捷 emit 函数 — 通过全局总线发布事件。

    兼容 rsi_loop.py 中的 emit(RSIEventType.PHASE_CHANGE, round=N, ...) 调用。
    """
    bus = get_event_bus()
    # 从 kwargs 提取标准字段
    round_num = kwargs.pop("round", 0)
    phase = kwargs.pop("phase", "")
    # 剩余 kwargs 作为 detail
    event = RSIEvent(
        event_type=event_type.value if isinstance(event_type, RSIEventType) else str(event_type),
        phase=phase,
        round=round_num,
        detail=kwargs,
    )
    bus.emit_event(event)


async def subscribe_events(replay: int = 20) -> AsyncIterator[RSIEvent]:
    """便捷订阅函数 — 返回全局总线的事件异步迭代器。"""
    return get_event_bus().subscribe(replay=replay)


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def _utc_now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()