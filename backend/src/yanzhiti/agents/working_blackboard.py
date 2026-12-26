# -*- coding: utf-8 -*-
"""运行时全局工作空间黑板 —— 启发自"全局工作空间(GWS)"意识架构。

核心思想：智能需要一个把分散模块（planner / 经验检索 / 成长原则 / 工具结果 /
待决策项）信息**汇聚 + 广播**的中枢，而不是各模块各自为政、靠每次重新理解
上下文来协作。对应 YANZHITI 已有的 team 模式"成员各说各话 / 卡 busy"痛点。

本模块提供一个**单会话级**的 WorkingBlackboard：
* 在 agent 思考前把当前汇聚态作为 system hint 广播给模型（全局广播）；
* 每次工具调用后把关键结论回写黑板（信息汇聚）；
* 容量有界（默认 ~20 个激活槽位，呼应"J-space 同时约 20 概念"的工程化约束），
  超出时按 priority + last_used 淘汰最弱槽位，避免上下文膨胀。

零依赖、纯数据结构，开关：``YANZHITI_BLACKBOARD_ENABLED=1``。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

_BLACKBOARD_TAG = "yanzhiti_working_blackboard"


class SlotKind(str, Enum):
    """黑板槽位的来源种类。"""

    TASK = "task"                  # 当前任务 / 子目标
    EXPERIENCE = "experience"      # 检索到的经验提示
    GROWTH = "growth"              # 激活的成长原则
    TOOL_RESULT = "tool_result"    # 工具产出结论
    PENDING = "pending"            # 待决策 / 阻塞项
    HYPOTHESIS = "hypothesis"      # 当前假设 / 中间推断


@dataclass
class BlackboardSlot:
    """黑板上的一个激活概念/信息单元。"""

    kind: SlotKind
    key: str
    content: str
    priority: float = 1.0          # 越重要越不易被淘汰
    last_used: float = field(default_factory=time.time)
    source: str = ""               # 来源标识（如 tool 名 / 经验 id）

    def touch(self) -> None:
        self.last_used = time.time()


@dataclass
class WorkingBlackboard:
    """单会话全局工作空间。容量有界，按 priority × 新鲜度淘汰。"""

    max_slots: int = 20
    slots: dict[str, BlackboardSlot] = field(default_factory=dict)
    # 工作记忆分块约束（Cowan 2001: 约 4±1 个 chunk）
    chunk_threshold: int = 4          # 全局广播的"激活单元"上限
    chunk_priority_floor: float = 1.0  # 优先级 >= 此值各自占 1 单元；低于则聚合

    # ── 写 ────────────────────────────────────────────────────────
    def put(
        self,
        kind: SlotKind,
        key: str,
        content: str,
        *,
        priority: float = 1.0,
        source: str = "",
    ) -> None:
        slot = BlackboardSlot(
            kind=kind, key=key, content=content[:2000],
            priority=priority, source=source,
        )
        self.slots[key] = slot
        self._evict_if_needed()

    def touch(self, key: str) -> None:
        s = self.slots.get(key)
        if s:
            s.touch()

    # ── 读 ────────────────────────────────────────────────────────
    def get(self, key: str) -> Optional[str]:
        s = self.slots.get(key)
        if s:
            s.touch()
            return s.content
        return None

    def snapshot_text(self) -> str:
        """把当前黑板序列化为可广播的 system hint。

        应用"工作记忆分块(chunking)"约束（Cowan 2001: 短时记忆约 4±1 个
        chunk；Miller 的 7±2 经重新解释实为 chunk 数）。当活跃槽位超过
        ``chunk_threshold`` 时，同 kind 的低优先级槽位被聚合成单一 chunk 行，
        既保持"有效广播单元≈4"避免 context 膨胀，又不丢失信息（聚合行内含多条）。
        """
        if not self.slots:
            return ""
        # 先按 kind 分组并按优先级排序
        by_kind: dict[SlotKind, list[BlackboardSlot]] = {}
        for s in self.slots.values():
            by_kind.setdefault(s.kind, []).append(s)
        for items in by_kind.values():
            items.sort(key=lambda x: (x.priority, x.last_used), reverse=True)

        active_units = 0
        chunked: list[tuple[SlotKind, list[str]]] = []  # (kind, lines)
        for kind in SlotKind:
            items = by_kind.get(kind)
            if not items:
                continue
            # 高优先级槽位各自占据一个"激活单元"
            head_items = [
                s for s in items
                if s.priority >= self.chunk_priority_floor
            ]
            tail_items = [
                s for s in items
                if s.priority < self.chunk_priority_floor
            ]
            unit_lines: list[str] = []
            for s in head_items:
                head = f"[{s.source}] " if s.source else ""
                unit_lines.append(f"- {head}{s.content}")
                active_units += 1
            # 超出 chunk 预算的部分聚合为 chunk（保留信息，压缩单元数）
            if tail_items:
                if active_units >= self.chunk_threshold:
                    bundle = "; ".join(
                        (f"[{s.source}] " if s.source else "") + s.content
                        for s in tail_items
                    )
                    unit_lines.append(
                        f"- [CHUNK] {kind.value} 聚合({len(tail_items)}项): {bundle}"
                    )
                    active_units += 1
                else:
                    for s in tail_items:
                        head = f"[{s.source}] " if s.source else ""
                        unit_lines.append(f"- {head}{s.content}")
                        active_units += 1
            chunked.append((kind, unit_lines))

        lines = [
            "<working-blackboard>",
            f"【当前全局工作空间（决策前请先读此汇聚态；活跃单元={active_units}）】",
        ]
        for kind, unit_lines in chunked:
            lines.append(f"\n# {kind.value}")
            lines.extend(unit_lines)
        lines.append("</working-blackboard>")
        return "\n".join(lines)

    # ── 淘汰 ──────────────────────────────────────────────────────
    def _evict_if_needed(self) -> None:
        while len(self.slots) > self.max_slots:
            # 淘汰 priority 最低、最久未用的槽位
            victim_key = min(
                self.slots,
                key=lambda k: (self.slots[k].priority, self.slots[k].last_used),
            )
            del self.slots[victim_key]


# ── 会话级黑板注册表（contextvars 之外，用 dict 按 conversation 隔离） ──
_BOARDS: dict[str, WorkingBlackboard] = {}


def get_blackboard(conversation_id: str, *, max_slots: int = 20) -> WorkingBlackboard:
    """取（或建）某会话的黑板。"""
    board = _BOARDS.get(conversation_id)
    if board is None:
        chunk_threshold = EnvVarLoader.get_int(
            "YANZHITI_BLACKBOARD_CHUNK_THRESHOLD", 4
        )
        board = WorkingBlackboard(
            max_slots=max_slots, chunk_threshold=chunk_threshold
        )
        _BOARDS[conversation_id] = board
    return board


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_BLACKBOARD_ENABLED", False)


def build_broadcast_hint(conversation_id: str) -> str:
    """生成可注入 context 的全局广播 hint（空串=无内容/未启用）。"""
    if not enabled():
        return ""
    board = get_blackboard(conversation_id)
    return board.snapshot_text()


def clear_blackboard(conversation_id: str) -> None:
    _BOARDS.pop(conversation_id, None)


__all__ = [
    "SlotKind",
    "BlackboardSlot",
    "WorkingBlackboard",
    "get_blackboard",
    "enabled",
    "build_broadcast_hint",
    "clear_blackboard",
    "BLACKBOARD_HINT_TAG",
]

BLACKBOARD_HINT_TAG = _BLACKBOARD_TAG
