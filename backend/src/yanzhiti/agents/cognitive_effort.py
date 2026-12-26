# -*- coding: utf-8 -*-
"""认知努力调度器 —— 启发自"双过程理论(系统1/系统2)"与"测试时计算缩放律(TTC)"。

核心思想（来自前沿文献）：
* Kahneman 双过程：系统1 快速直觉、系统2 慢思考审慎。人类依任务难度自动分配。
* 2025 年 "test-time compute scaling law"：在推理阶段投入的计算（self-verify、
  best-of-n、长 CoT）与最终质量呈幂律提升，且常比单纯增大模型更划算。
* 过度思考(overthinking)研究：小模型在简单题上浪费 80%+ token，需"努力门控"。

本模块提供纯启发式的 **任务复杂度 → 认知努力等级** 映射，供 ReactAgent 在
_reply 前决定：
  - 是否启用 slow thinking（更长 CoT / 自我验证）；
  - 自我验证的候选数（best-of-n 的 n）；
  - 是否走黑板全局广播（高复杂度才值得聚合全局信息）。

零依赖、默认开启（``YANZHITI_COGNITIVE_EFFORT_ENABLED=1``，可由 EnvVar 关）。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

# 低复杂度信号：越短、越口语化、越无工具需求 → 系统1
# 注意：中文无词边界，\b 不生效，故中文关键词用"包含"匹配（去 \b）。
_LOW_COMPLEXITY_HINTS = [
    r"(你好|您好|hi|hello|谢谢|感谢|thanks|ok|好的|好|yes|no|请问)",
    r"[？?]$",  # 单句疑问
]
_HIGH_COMPLEXITY_HINTS = [
    # 中文关键词（含 CJK，用直接包含匹配，不用 \b）
    r"(分析|设计|实现|重构|修复|优化|比较|论证|评估|规划|推导|调试|debug|bug)",
    # 英文关键词（仍用 \b 词边界）
    r"\b(compute|implement|design|refactor|optimize|prove|analyze|evaluate|plan)\b",
    r"```",          # 含代码块
    r"(步骤|step)",  # 多步
    r"\d+",          # 含数字/量化
]


@dataclass
class EffortPlan:
    """一次任务建议的认知努力分配。"""

    level: str              # "system1" | "system2" | "deep"
    use_slow_thinking: bool
    self_verify_candidates: int   # best-of-n 的 n（0=不验证）
    use_blackboard: bool
    reason: str

    def to_dict(self) -> dict:
        return {
            "level": self.level,
            "use_slow_thinking": self.use_slow_thinking,
            "self_verify_candidates": self.self_verify_candidates,
            "use_blackboard": self.use_blackboard,
            "reason": self.reason,
        }


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_COGNITIVE_EFFORT_ENABLED", True)


def plan_effort(*, query: str, has_tools: bool = False, history_turns: int = 0) -> EffortPlan:
    """根据查询与上下文估算认知努力等级。

    Args:
        query: 用户查询文本。
        has_tools: 当前 agent 是否挂载工具（有工具 → 复杂任务可拆解 → 倾向系统2）。
        history_turns: 历史对话轮数（长上下文 → 需更强全局整合）。
    """
    q = (query or "").strip()
    low = sum(1 for p in _LOW_COMPLEXITY_HINTS if re.search(p, q, re.I))
    high = sum(1 for p in _HIGH_COMPLEXITY_HINTS if re.search(p, q, re.I))
    score = high * 2 - low + (1 if has_tools else 0) + min(history_turns // 4, 2)

    if score <= 0:
        return EffortPlan(
            level="system1",
            use_slow_thinking=False,
            self_verify_candidates=0,
            use_blackboard=False,
            reason="低复杂度：走系统1快速直觉，不启用慢思考/黑板",
        )
    if score <= 4:
        return EffortPlan(
            level="system2",
            use_slow_thinking=True,
            self_verify_candidates=2,
            use_blackboard=history_turns >= 4,
            reason="中复杂度：系统2慢思考 + best-of-2 自验证",
        )
    return EffortPlan(
        level="deep",
        use_slow_thinking=True,
        self_verify_candidates=3,
        use_blackboard=True,
        reason="高复杂度：深度慢思考 + best-of-3 自验证 + 全局黑板整合",
    )


__all__ = [
    "EffortPlan",
    "enabled",
    "plan_effort",
]
