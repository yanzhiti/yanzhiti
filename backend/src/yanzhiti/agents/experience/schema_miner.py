# -*- coding: utf-8 -*-
"""图式沉淀（Schema Acquisition）—— 蓝图 P0-B。

理论来源（认知科学 + 2025 前沿）：
  * 专家经验 = 把高频共现的多步操作**压缩为图式(schema)**，
    一条图式规则替代 N 条零散经验（Anderson ACT-R 的 production compilation）。
  * 对应 YANZHITI：把"同一任务类型下反复成功出现的工具序列"合并为一条
    playbook 级图式，降低 ExperienceRetriever 的检索噪音、提升小模型复用率。

实现：
  * 周期性扫描 ExperienceStore 中某 task_type 的成功记录；
  * 统计"成功工具序列"的共现频次；
  * 频次 ≥ min_support 且跨 ≥ min_distinct 条记录出现的序列 → 合成图式候选，
    交由 PlaybookDistiller 落盘为 playbook（复用既有蒸馏通道，零重复造轮子）。

零依赖、默认开启（``YANZHITI_SCHEMA_MINER_ENABLED=1``）。
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from ...constant import EnvVarLoader
from .store import get_experience_store

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_SCHEMA_MINER_ENABLED", True)


def _sequence_key(seq: list[str], window: int = 3) -> tuple:
    """把工具序列按滑动窗口切成 n-gram 键（保留顺序）。"""
    if len(seq) < window:
        return tuple(seq)
    return tuple(seq[:window])


def mine_schemas(
    *,
    min_support: int = 3,
    min_distinct_records: int = 3,
    top_k: int = 10,
) -> list[dict]:
    """扫描经验库，返回高频成功工具序列（图式候选）。

    Returns:
        List of {sequence, support, distinct_records, task_type}
    """
    store = get_experience_store()
    if not store.enabled:
        return []
    try:
        records = store.all_records()
    except Exception:
        logger.exception("[SchemaMiner] failed to read store")
        return []

    # task_type -> Counter(sequence_key)
    per_type: dict[str, Counter] = {}
    per_type_distinct: dict[str, dict[tuple, set]] = {}
    for rec in records:
        # 仅用成功记录（过滤掉失败/部分）
        is_success = (
            rec.outcome.value == "success"
            if hasattr(rec.outcome, "value") else str(rec.outcome) == "success"
        )
        if not is_success:
            continue
        seq = list(getattr(rec, "successful_tool_sequence", []) or [])
        if not seq:
            continue
        ttype = rec.task_type
        key = _sequence_key(seq)
        per_type.setdefault(ttype, Counter())[key] += 1
        per_type_distinct.setdefault(ttype, {}).setdefault(key, set()).add(id(rec))

    candidates: list[dict] = []
    for ttype, counter in per_type.items():
        distinct_map = per_type_distinct.get(ttype, {})
        for key, support in counter.items():
            distinct = len(distinct_map.get(key, set()))
            if support >= min_support and distinct >= min_distinct_records:
                candidates.append({
                    "sequence": list(key),
                    "support": support,
                    "distinct_records": distinct,
                    "task_type": ttype,
                })
    candidates.sort(key=lambda c: (c["support"], c["distinct_records"]), reverse=True)
    return candidates[:top_k]


__all__ = [
    "enabled",
    "mine_schemas",
]
