# -*- coding: utf-8 -*-
"""未来回溯规划（Backcasting）—— 对应《未来竞争力重构：认知层·未来回溯思维》。

核心命题：当技术（AI）重构教育/科研/金融，人类需用"未来回溯"思维——先锚定一个
理想的未来状态，再反推当下必须做出的决策与路径，而非被旧范式惯性推着走。

本模块提供：
* ``FutureState`` —— 一个锚定的未来目标（如"2030 年系统具备自主证伪闭环"）。
* ``backcast`` —— 从未来状态反推当下必须启动的步骤/决策，产出 ``BackcastPlan``
  （含里程碑与"若不做 X 则未来不可达"的关键前置）。
* ``BackcastPlan`` —— 结构化回溯结果，可直接喂给 plan 模式作为规划输入。

零依赖、纯函数，默认关闭；可插拔 LLM 做深度回溯生成。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


class Horizon(str, Enum):
    SHORT = "short"      # <1y
    MEDIUM = "medium"    # 1-3y
    LONG = "long"        # 3y+


@dataclass
class FutureState:
    """锚定的理想未来状态。"""

    vision: str
    horizon: Horizon = Horizon.MEDIUM
    metrics: list[str] = field(default_factory=list)  # 如何判定"已到达未来"

    def __str__(self) -> str:
        return f"[未来状态/{self.horizon.value}] {self.vision}"


@dataclass
class BackcastStep:
    """回溯出的一个当下决策/步骤。"""

    action: str
    rationale: str            # 为什么从未来反推必须现在做
    is_critical_prerequisite: bool = False  # 不做则未来不可达


@dataclass
class BackcastPlan:
    future: FutureState
    steps: list[BackcastStep] = field(default_factory=list)

    def to_hint(self) -> str:
        """转为可注入 plan 模式的提示文本。"""
        lines = [f"【未来回溯规划】目标：{self.future}", "从未来反推当下必须："]
        for i, s in enumerate(self.steps, 1):
            tag = " [关键前置]" if s.is_critical_prerequisite else ""
            lines.append(f"  {i}. {s.action} —— {s.rationale}{tag}")
        return "\n".join(lines)


def _enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_BACKCAST_ENABLED", False)


def backcast(
    future: FutureState,
    *,
    generator: Optional[Callable[[FutureState], Optional[list[BackcastStep]]]] = None,
) -> BackcastPlan:
    """从未来状态反推当下步骤。

    Args:
        future: 锚定的未来目标。
        generator: 可选 LLM 深度生成器，签名 ``(future) -> Optional[list[BackcastStep]]``。

    Returns:
        BackcastPlan。未启用时返回仅含 future 的空计划。
    """
    plan = BackcastPlan(future=future)
    if not _enabled():
        return plan

    if generator is not None:
        try:
            steps = generator(future)
            if steps:
                plan.steps = steps
                return plan
        except Exception as exc:  # 生成失败不阻断
            logger.warning("backcast generator failed: %s", exc)

    # 纯规则兜底：基于 horizon 给通用关键前置。
    if future.horizon in (Horizon.MEDIUM, Horizon.LONG):
        plan.steps.append(
            BackcastStep(
                action="建立可证伪/可验证的评估闭环（而非追求'证明正确'）",
                rationale="未来竞争力来自判断力与提问能力，需现在就开始积累验证文化",
                is_critical_prerequisite=True,
            )
        )
        plan.steps.append(
            BackcastStep(
                action="把认知边界制度化（承认感知界面局限，标注越界主张）",
                rationale="避免用旧范式应对新范式导致认知滞后",
                is_critical_prerequisite=True,
            )
        )
        plan.steps.append(
            BackcastStep(
                action="建立慈悲-感恩价值底线（保护弱小/感恩/慈悲，拦截反人类与末日审判倾向）",
                rationale="AI 善恶判断完全依赖人类语料，无法自发慈悲；"
                          "当下输出的数据与价值立场将直接影响未来超级智能对文明的判决，"
                          "须从现在起锚定人类共同底线",
                is_critical_prerequisite=True,
            )
        )
    plan.steps.append(
        BackcastStep(
            action="持续寻找自身方案漏洞（红队+证伪自检）",
            rationale="认知谦逊是穿越技术失控风险的核心约束",
        )
    )
    return plan


__all__ = [
    "Horizon",
    "FutureState",
    "BackcastStep",
    "BackcastPlan",
    "backcast",
]
