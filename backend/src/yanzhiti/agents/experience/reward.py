# -*- coding: utf-8 -*-
"""过程奖励 / 逐步验证（PRM / RLVR 思路）—— 蓝图 P0-A。

理论来源（2025 前沿）：
  * 结果级奖励稀疏且易"蒙对"；步骤级可验证奖励（Process Reward Model,
    PRM）显著提升推理可靠性（Lightman 2023 → 2025 推理强化 RLVR）。
  * 不必每次调用 LLM 做验证——对结构化/可观测工具结果做**廉价规则验证**
    （如 web_search 返回即视为该步成功、code 执行无异常即正确），
    即可把 reasoning_trace 中每步的 ``outcome_correct`` 写真，
    供蒸馏门禁区分"蒙对 vs 真推理"。

本模块提供纯规则的逐步验证器，零依赖、默认开启
（``YANZHITI_PROCESS_REWARD_ENABLED=1``，可关）。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from ...constant import EnvVarLoader

logger = logging.getLogger(__name__)


# 工具名（小写子串）→ 该步"成功即视为推理正确"的可信度权重
# 可信工具：结果可观测、失败即明确报错 → 成功即高概率真推理
_TRUSTED_TOOLS = ("web_search", "search", "fetch", "read", "get", "compute", "calc")
# 高风险工具：成功也可能侥幸（如 code 执行返回但逻辑错）→ 成功只给弱信号
_RISKY_TOOLS = ("write", "edit", "exec", "run", "send", "post", "delete", "create")


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_PROCESS_REWARD_ENABLED", True)


def verify_step(
    *,
    tool_name: str,
    is_error: bool,
    output_hint: str = "",
) -> Optional[bool]:
    """对单步工具执行做廉价验证，返回该步推理是否正确（None=不确定）。

    Args:
        tool_name: 工具名。
        is_error: 执行是否报错/被拒。
        output_hint: 工具输出片段（可选；用于检测空结果等弱信号）。
    """
    if is_error:
        return False  # 明确失败 → 该步推断被证伪
    name = (tool_name or "").lower()
    # 空输出视为弱失败（搜不到 / 读到空）
    if output_hint and len(output_hint.strip()) == 0:
        return False
    if any(k in name for k in _TRUSTED_TOOLS):
        # 可信工具成功 → 高概率该步推理正确
        return True
    if any(k in name for k in _RISKY_TOOLS):
        # 高风险工具成功 → 仅给弱正信号（不强行判对，留给后续语义验证）
        return None
    # 其余：成功默认视为正确（大多数工具成功即达成目标）
    return True


def aggregate_reward(reasoning_steps: list[dict]) -> dict:
    """汇总推理链的逐步奖励，产出"真推理占比"等信号（供蒸馏门禁使用）。

    Returns:
        dict: {total, verified_correct, verified_wrong, uncertain, genuine_ratio}
        genuine_ratio = 被验证为正确的步数 / 总步数（None 不计入分母）。
    """
    total = len(reasoning_steps)
    correct = sum(1 for s in reasoning_steps if s.get("outcome_correct") is True)
    wrong = sum(1 for s in reasoning_steps if s.get("outcome_correct") is False)
    uncertain = sum(1 for s in reasoning_steps if s.get("outcome_correct") is None)
    denom = correct + wrong
    genuine_ratio = (correct / denom) if denom else 0.0
    return {
        "total": total,
        "verified_correct": correct,
        "verified_wrong": wrong,
        "uncertain": uncertain,
        "genuine_ratio": genuine_ratio,
    }


__all__ = [
    "enabled",
    "verify_step",
    "aggregate_reward",
]
