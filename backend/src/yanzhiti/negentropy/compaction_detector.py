# -*- coding: utf-8 -*-
"""压缩可靠性检测器（借鉴 XINGZIERAI51 的 reliability/detectors/compaction.py）。

上下文压缩（compaction）是 LLM 长对话的必经之路，但压缩可能**丢弃关键的显式
指令**——例如用户写下的硬性约束、工具调用的关键结果、已确认的决策。压缩后
模型若"忘了"这些指令，会偏离用户意图而不自知（XINGZIERAI 称为
``FrequentCompaction`` 信号导致的"关键指令静默丢失"）。

本模块在压缩发生时扫描被丢弃的消息，识别其中的"关键指令签名"，并给出处置建议：
* PASS: 丢弃消息中无可疑关键指令，压缩安全。
* REITERATE: 丢弃消息含关键指令，建议在下一次模型调用前**主动重述**该指令。
* DEGRADE: 关键指令丢失且无法无损重述（如工具结果含唯一 ID），建议降级
  （要求用户确认或切换更稳的模型）。

与 XINGZIERAI51 的差异：不依赖其 ``AnomalyEvent``/``B2`` 信号框架，而是直接
产出 ``CompactionVerdict``，由 ``runtime_hooks.record_context_loss`` 接入
YANZHITI04 的 metrics 体系（``record_context_loss`` 已存在，本模块是它的
"语义层"补充）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)


class CompactionVerdict(str, Enum):
    PASS = "pass"          # 压缩安全
    REITERATE = "reiterate"  # 需重述关键指令
    DEGRADE = "degrade"    # 关键指令丢失不可恢复，建议降级


# 关键指令的指纹：出现这些模式的内容被压缩丢弃时需警惕。
_KEYWORD_PATTERNS = [
    # 显式约束 / 禁止
    re.compile(r"(必须|禁止|不要|不能|务必|always|never|must not|do not|forbidden)", re.I),
    # 工具调用 / 工具结果（含唯一 ID 的结果最危险）
    re.compile(r"(tool_call|tool_result|调用|工具|返回结果|request_id|task_id)", re.I),
    # 已确认的决策
    re.compile(r"(已确认|已决定|决定使用|我们的方案|最终方案|confirmed|decided)", re.I),
    # 凭据 / 唯一标识
    re.compile(r"(api[_-]?key|token|password|密钥|secret|uuid|hash)", re.I),
]

# 唯一标识类模式：一旦被压缩且无法重述，则判定 DEGRADE。
_UNRECOVERABLE_PATTERNS = [
    re.compile(r"(request_id|task_id|uuid|hash|api[_-]?key|token|password|密钥|secret)", re.I),
]


@dataclass
class DroppedItem:
    index: int
    snippet: str
    matched: List[str] = field(default_factory=list)


@dataclass
class CompactionReport:
    verdict: CompactionVerdict
    dropped_total: int
    suspicious: List[DroppedItem]
    detail: str = ""

    def to_dict(self) -> dict:
        return {
            "verdict": self.verdict.value,
            "dropped_total": self.dropped_total,
            "suspicious_count": len(self.suspicious),
            "detail": self.detail,
        }


def _snippet(text: str, limit: int = 80) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:limit]


def detect_compaction_loss(
    dropped_messages: Iterable[dict],
    *,
    reiterate_threshold: int = 1,
) -> CompactionReport:
    """扫描被压缩丢弃的消息，识别关键指令丢失风险。

    Args:
        dropped_messages: 被丢弃的消息列表（每项需含 ``role``/``content``，
            或可序列化为字符串）。
        reiterate_threshold: 触发 REITERATE 的可疑项数量阈值。

    Returns:
        CompactionReport。
    """
    suspicious: List[DroppedItem] = []
    degrade = False
    dropped = list(dropped_messages)

    for idx, msg in enumerate(dropped):
        content = _extract_content(msg)
        if not content:
            continue
        matched: List[str] = []
        for pat in _KEYWORD_PATTERNS:
            if pat.search(content):
                matched.append(pat.pattern)
        if matched:
            item = DroppedItem(index=idx, snippet=_snippet(content), matched=matched)
            suspicious.append(item)
            # 含不可恢复的唯一标识 -> 判定降级
            if any(p.search(content) for p in _UNRECOVERABLE_PATTERNS):
                degrade = True

    if degrade:
        return CompactionReport(
            verdict=CompactionVerdict.DEGRADE,
            dropped_total=len(dropped),
            suspicious=suspicious,
            detail="关键唯一标识/凭据被压缩丢弃，无法无损重述",
        )
    if len(suspicious) >= reiterate_threshold:
        return CompactionReport(
            verdict=CompactionVerdict.REITERATE,
            dropped_total=len(dropped),
            suspicious=suspicious,
            detail=f"压缩丢弃 {len(suspicious)} 条含关键指令的消息，建议主动重述",
        )
    return CompactionReport(
        verdict=CompactionVerdict.PASS,
        dropped_total=len(dropped),
        suspicious=suspicious,
    )


def _extract_content(msg: object) -> str:
    """从各种消息形态中抽取可扫描文本。"""
    if isinstance(msg, str):
        return msg
    if isinstance(msg, dict):
        c = msg.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):  # multimodal content blocks
            parts = []
            for block in c:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            return " ".join(parts)
        if isinstance(c, (int, float)):
            return str(c)
        # 工具结果常以 dict 形式藏在 content
        return str(msg.get("content", ""))
    if isinstance(msg, (int, float)):
        return str(msg)
    return ""


__all__ = [
    "CompactionVerdict",
    "CompactionReport",
    "DroppedItem",
    "detect_compaction_loss",
]
