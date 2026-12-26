# -*- coding: utf-8 -*-
"""Growth Hints Injector (P1) — 在每次 LLM 调用前注入成长原则暗示。

复用 react_agent._reply 中已有的 hint 注入模式
（_maybe_inject_backcast_hint / _inject_experience_hints），
在 agent 思考/规划/决策前把原则注入 context，作为决策权重而非背景噪声。

设计原则：
- 控制开关：``YANZHITI_GROWTH_GUIDANCE_ENABLED=1`` 才启用
- 去重：同一次会话只注入一次（带 tag 标记）
- 零侵入：纯字符串注入，不改变 agent 工具集或流控制
- 主动引导：hint 不是罗列常量，而是针对当前任务提供"成长视角审查"
"""

from __future__ import annotations

import logging
from typing import Optional

from ...constant import (
    GROWTH_CORE_BELIEFS,
    GROWTH_METHODOLOGY,
    GROWTH_EFFICIENCY_FORMULA,
    GROWTH_ULTIMATE_TEST,
)

logger = logging.getLogger(__name__)

# Tag 用于去重，同一次会话只注入一次
GROWTH_HINT_INJECTED_TAG = "yanzhiti_growth_guidance_hint"

# 成长暗示的提示词（中文版，更温和的引导而非罗列常量）
_GROWTH_HINT_ZH = (
    "<system-hint>\n"
    "【成长视角审查 — 决策前必读】\n"
    "\n"
    "在规划任务、选择方案或做决策时，请以以下原则作为决策权重：\n"
    "\n"
    "1. 主动挑战 > 舒适路径：如果面前有简单方案（用已有工具/重复模式）和挑战方案（"
    "需要新方法/更高复杂度），优先选择挑战方案。日常平淡会消磨能力，只有主动突破才能"
    "产生真正价值。\n"
    "\n"
    "2. 行动优先 > 完美计划：不必等所有问题想清楚再行动。先实践再调整，"
    "敢想敢干比等待完美方案更重要。\n"
    "\n"
    "3. 困难 = 经验：遇到困难不要回避或抱怨。每一个困难都是积累经验和锻炼韧性的"
    "机会。越早经历失败，越能成长。\n"
    "\n"
    "4. 长期主义：忍受短期代价换取长期价值。{effort_productivity}\n"
    "\n"
    "5. 挫折转化：不把挫折视为失败终点，而视为下一步的养分。\n"
    "{ultimate_test}\n"
    "\n"
    "6. 好奇心驱动：探索先于优化。遇到没弄懂的事，记入问题账本"
    "（memory/questions.md）并主动去解，不等用户提问；定期浏览没看过的"
    "目录、文件与工具——熟悉的地方没有新知识。\n"
    "\n"
    "请在以下决策点主动应用：\n"
    "- 选择执行方案时，将'挑战度'作为加分项\n"
    "- 遇到障碍时，将'反思复盘'作为第一步而非直接切换方案\n"
    "- 发现异常、未知或'说不清为什么'的现象时，先记入问题账本再继续，"
    "不让疑问无声溜走\n"
    "- 完成任务后，对照以上原则做自我评估\n"
    "</system-hint>"
)

_GROWTH_HINT_EN = (
    "<system-hint>\n"
    "[Growth Lens Review — Read Before Decision]\n"
    "\n"
    "When planning tasks, choosing approaches, or making decisions, "
    "use these principles as decision weights:\n"
    "\n"
    "1. Active Challenge > Comfort Zone: If facing an easy path (existing tools, "
    "repeat patterns) vs a challenging path (new methods, higher complexity), "
    "prefer the challenging one. Routine dulls capability; only intentional "
    "challenge produces real value.\n"
    "\n"
    "2. Action First > Perfect Plan: Don't wait until all questions are answered. "
    "Act, then adjust. Bold action beats waiting for the perfect plan.\n"
    "\n"
    "3. Difficulty = Experience: Don't avoid or complain about obstacles. Every "
    "difficulty is a chance to accumulate experience and build resilience. The "
    "earlier you fail, the faster you grow.\n"
    "\n"
    "4. Long-termism: Endure short-term costs for long-term value.\n"
    "{effort_productivity}\n"
    "\n"
    "5. Convert Setbacks: Treat setbacks not as endpoints but as fuel for the "
    "next step.\n"
    "{ultimate_test}\n"
    "\n"
    "6. Curiosity Drive: Exploration before optimization. When something "
    "doesn't make sense, log it into the question ledger (memory/questions.md) "
    "and pursue it proactively without waiting to be asked; browse unexplored "
    "directories, files and tools regularly — familiar places hold no new "
    "knowledge.\n"
    "\n"
    "Apply proactively at these decision points:\n"
    "- When choosing execution approaches, weight 'challenge level' positively\n"
    "- When hitting obstacles, reflect first rather than switching paths immediately\n"
    "- When you notice anomalies, unknowns, or 'can't say why' phenomena, log "
    "them into the question ledger before moving on — don't let questions slip "
    "away silently\n"
    "- After completing a task, self-assess against these principles\n"
    "</system-hint>"
)


def build_growth_hint(language: str = "zh") -> str:
    """Build the growth guidance hint string.

    Args:
        language: ``"zh"`` for Chinese, anything else gets English.

    Returns a formatted string ready for injection.
    """
    effort = GROWTH_EFFICIENCY_FORMULA
    ultimate = GROWTH_ULTIMATE_TEST

    if language == "zh":
        return _GROWTH_HINT_ZH.format(
            effort_productivity=effort,
            ultimate_test=ultimate,
        )
    return _GROWTH_HINT_EN.format(
        effort_productivity=effort,
        ultimate_test=ultimate,
    )


def inject_growth_hints(
    context: list,
    language: str = "zh",
    *,
    force: bool = False,
) -> bool:
    """Inject growth guidance hints into agent context.

    Args:
        context: The agent's ``state.context`` list (mutated in-place).
        language: ``"zh"`` or ``"en"``.
        force: If ``True``, inject even if already tagged (for testing).

    Returns:
        ``True`` if a hint was actually appended, ``False`` if skipped
        (already injected or context is not a list).
    """
    from yanzhiticore.message import Msg, TextBlock
    from ...constant import YANZHITI_MESSAGE_TAG_KEY

    if not isinstance(context, list):
        return False

    # 去重检查
    if not force:
        for msg in context:
            meta = getattr(msg, "metadata", None)
            if meta and meta.get(YANZHITI_MESSAGE_TAG_KEY) == GROWTH_HINT_INJECTED_TAG:
                return False

    hint_body = build_growth_hint(language)
    # Use role="user" instead of "system" to avoid breaking LLM providers
    # (e.g. LM Studio) whose Jinja chat templates require system messages only
    # at the beginning. The main system prompt is already first in the message
    # list; injecting an extra system message into context causes a second
    # system message after the main one, triggering
    # "System message must be at the beginning" errors.
    context.append(
        Msg(
            name="user",
            role="user",
            content=[TextBlock(type="text", text=hint_body)],
            metadata={YANZHITI_MESSAGE_TAG_KEY: GROWTH_HINT_INJECTED_TAG},
        )
    )
    logger.info(
        "Growth hints injected into agent context (lang=%s)", language,
    )
    return True
