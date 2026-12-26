# -*- coding: utf-8 -*-
"""元学习 / 跨任务快速适配（Task Fingerprint Router）—— 蓝图 P1-E。

理论来源（2025 前沿）：
  * 元学习"学会学习"：LLM 的 in-context learning 近似隐式梯度下降，
    但跨任务快速适配仍需显式的"任务指纹 → 有效策略"记忆。
  * 对 YANZHITI：把历史成功任务的 ``task_signature``（store 已计算的指纹）
    聚合成"指纹簇 → 最佳工具序列 / 激活原则"映射，新任务命中簇即秒级复用，
    无需从零探索（类似 few-shot 路由 + 专家策略检索）。

实现：周期性从经验库构建路由表；运行时 ``route(query)`` 用 store 的分类器
拿到 task_type，再查该 type 的高频成功策略。零依赖、默认关闭
（``YANZHITI_TASK_ROUTER_ENABLED=1``）。
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any, Optional

from ...constant import EnvVarLoader
from .store import get_experience_store, _classify_task_type

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_TASK_ROUTER_ENABLED", False)


class TaskRouter:
    """维护 task_type → 高频成功策略 的路由表。"""

    def __init__(self) -> None:
        self._best_tools: dict[str, list[str]] = {}
        self._support: dict[str, int] = {}

    def rebuild(self) -> int:
        """从经验库重建路由表。返回纳入的 task_type 数。

        注意：用 store 的分类器重新对 intent_summary 分类，保证 route()
        查询与重建处于同一标签空间（避免记录自带 task_type 与分类器标签不一致）。
        """
        store = get_experience_store()
        if not store.enabled:
            return 0
        records = store.all_records()
        seq_counter: dict[str, Counter] = {}
        for rec in records:
            is_success = (
                rec.outcome.value == "success"
                if hasattr(rec.outcome, "value") else str(rec.outcome) == "success"
            )
            if not is_success:
                continue
            seq = list(getattr(rec, "successful_tool_sequence", []) or [])
            if not seq:
                continue
            try:
                ttype = _classify_task_type(rec.intent_summary or "")
            except Exception:
                ttype = rec.task_type
            seq_counter.setdefault(ttype, Counter())[tuple(seq)] += 1
        built = 0
        for ttype, counter in seq_counter.items():
            if not counter:
                continue
            best_seq, support = counter.most_common(1)[0]
            self._best_tools[ttype] = list(best_seq)
            self._support[ttype] = support
            built += 1
        logger.info("[TaskRouter] rebuilt: %d task_types, %s", built, self._support)
        return built

    def route(self, query: str) -> Optional[dict]:
        """给定查询，返回推荐策略（命中则非 None）。"""
        store = get_experience_store()
        if not store.enabled:
            return None
        try:
            ttype = _classify_task_type(query)
        except Exception:
            return None
        if ttype in self._best_tools:
            return {
                "task_type": ttype,
                "recommended_tools": self._best_tools[ttype],
                "support": self._support[ttype],
            }
        return None


# 模块级单例（与 store 同生命周期，进程内缓存）
_DEFAULT_ROUTER = TaskRouter()


def get_router() -> TaskRouter:
    return _DEFAULT_ROUTER


__all__ = [
    "TaskRouter",
    "get_router",
    "enabled",
]
