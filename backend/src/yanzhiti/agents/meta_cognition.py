# -*- coding: utf-8 -*-
"""元认知 advisor —— 借鉴 XINGZIERAI51 core/meta_cognition.py 设计。

提供两个零依赖纯函数式判定：

* ``satisficing``  —— "足够好即停"。当 agent 已有高置信、足够覆盖用户
  需求的候选答案时，不必再走更多轮工具调用/反思，直接交付以省 token。
* ``should_escalate`` —— 当置信过低 / 触及红线 / 组织阻力过高时，强制
  升级到人类，而不是让 agent 自信地给出错误答案。

这两个判定被设计为**纯函数**，不持有状态、不依赖 LLM，可直接挂到
react agent 的回复链路或 middleware 上。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# 触发强制升级的红线关键词（命中即视为 must_escalate，与置信度无关）。
_REDLINE_HINTS = (
    "法律风险", "违规", "违法", "安全事故", "数据泄露", "隐私", "合规",
    "legal risk", "violation", "illegal", "breach", "compliance",
    "删库", "rm -rf", "format", "生产环境", "production",
)

# 组织在降级/沙箱环境无法独立验证的信号。
_VERIFY_BLOCKED_HINTS = (
    "无法验证", "无法确认", "我不确定", "可能需要人工", "建议人工",
    "cannot verify", "not sure", "needs human",
)


@dataclass
class MetaDecision:
    """元认知判定结果。"""

    satisfice: bool = False          # 足够好，可停止
    escalate: bool = False           # 必须升级人类
    reasons: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:  # 任一为真即表示该做某种干预
        return self.satisfice or self.escalate


def satisficing(
    *,
    confidence: float,
    coverage: float,
    max_extra_steps: int = 0,
    extra_cost_ok: bool = False,
) -> bool:
    """判断当前候选答案是否已"足够好"，可停止进一步推理。

    Args:
        confidence: 候选答案的置信度 [0,1]。
        coverage: 对原始需求的覆盖度 [0,1]。
        max_extra_steps: 若还想再走的推理步数（>0 表示用户/任务允许深挖）。
        extra_cost_ok: 是否允许继续消耗 token 做更优解。

    Returns:
        是否应停止（satisfice）。
    """
    if max_extra_steps > 0 or extra_cost_ok:
        return False
    # 高置信 + 高覆盖 = 足够好。阈值保守以避免过早停。
    if confidence >= 0.8 and coverage >= 0.9:
        return True
    return False


def should_escalate(
    *,
    confidence: float,
    text: str = "",
    org_resistance: float = 0.0,
    sandbox_verified: bool = True,
) -> tuple[bool, list[str]]:
    """判断当前状态是否必须升级到人类。

    Args:
        confidence: 候选答案置信度 [0,1]。
        text: 候选答案/推理文本（用于红线关键词扫描）。
        org_resistance: 组织阻力估计 [0,1]（高 = 改动影响面大）。
        sandbox_verified: 是否已在沙箱内验证（未验证 = 脆弱）。

    Returns:
        (must_escalate, reasons)。
    """
    reasons: list[str] = []
    low = text.lower()

    if confidence < 0.35:
        reasons.append(f"confidence too low ({confidence:.2f})")

    if any(h in text for h in _REDLINE_HINTS):
        reasons.append("red-line topic detected")

    if org_resistance >= 0.7:
        reasons.append(f"high org resistance ({org_resistance:.2f})")

    if not sandbox_verified and any(h in low for h in _VERIFY_BLOCKED_HINTS):
        reasons.append("unverified + cannot self-validate")

    return (len(reasons) > 0, reasons)


def advise(
    *,
    confidence: float = 0.5,
    coverage: float = 0.5,
    text: str = "",
    org_resistance: float = 0.0,
    sandbox_verified: bool = True,
    max_extra_steps: int = 0,
    extra_cost_ok: bool = False,
) -> MetaDecision:
    """一次性给出元认知建议。优先 escalate（安全优先），其次 satisfice。"""
    esc, reasons = should_escalate(
        confidence=confidence,
        text=text,
        org_resistance=org_resistance,
        sandbox_verified=sandbox_verified,
    )
    if esc:
        return MetaDecision(satisfice=False, escalate=True, reasons=reasons)

    sat = satisficing(
        confidence=confidence,
        coverage=coverage,
        max_extra_steps=max_extra_steps,
        extra_cost_ok=extra_cost_ok,
    )
    if sat:
        return MetaDecision(
            satisfice=True, escalate=False, reasons=["answer good enough"]
        )
    return MetaDecision(reasons=[])


__all__ = [
    "MetaDecision",
    "satisficing",
    "should_escalate",
    "advise",
]
