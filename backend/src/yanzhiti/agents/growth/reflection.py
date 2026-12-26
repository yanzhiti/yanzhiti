# -*- coding: utf-8 -*-
"""Growth Reflection (P2) — 任务完成后用 LLM 对照成长原则进行复盘。

在 agent 完成任务后（POST_RESPONSE hook），用一个小型 LLM 调用评估
agent 本次表现对照成长原则的得分，结果写入 GrowthLedger 供后续规划参考。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── 复盘提示词 ──

_REFLECTION_PROMPT_ZH = """你是一个成长教练。请分析以下 AI agent 操作记录，对照成长原则打分。

## 成长原则（满分 1.0）
1. 主动创造挑战：是否主动选择了困难/有挑战的方案，而非走捷径/重复模式
2. 难事价值论：是否愿意做困难但有价值的事，而非回避
3. 早期挫折意义：遇到挫折时是否视为成长机会，而非放弃或抱怨
4. 行动优先：是否先行动再调整，而非过度规划等待完美
5. 长期主义：决策是否以长期价值为导向，而非短期便利
6. 挫折转化：是否以"如何从中学到东西"的视角处理失败，而非单纯切换路径或放弃

## Agent 操作记录
{task_log}

## 输出格式
请严格按照以下 JSON 格式输出（不要加 markdown 代码块标记，只输出纯 JSON）：
{{
  "principle_scores": {{
    "主动创造挑战": 0.0 ~ 1.0,
    "难事价值论": 0.0 ~ 1.0,
    "早期挫折意义": 0.0 ~ 1.0,
    "行动优先": 0.0 ~ 1.0,
    "长期主义": 0.0 ~ 1.0,
    "挫折转化": 0.0 ~ 1.0
  }},
  "violations": ["未遵循的原则名称"],
  "strengths": ["做得好的原则名称"],
  "summary": "一句话复盘总结，不超过 80 字"
}}
"""

_REFLECTION_PROMPT_EN = """You are a growth coach. Analyze the following AI agent execution trace
against growth principles and score each.

## Growth Principles (max score 1.0)
1. Active Challenge: Did the agent proactively choose a harder/challenging approach
   rather than shortcuts/repeat patterns?
2. Hard-Things Value: Did the agent embrace difficult but valuable work rather than avoid it?
3. Early Failure Value: When hitting errors, did the agent treat them as growth opportunities
   rather than giving up or complaining?
4. Action First: Did the agent act then adjust, rather than over-planning for perfection?
5. Long-termism: Were decisions guided by long-term value rather than short-term convenience?
6. Setback Conversion: Did the agent process failures with "what can I learn" mindset
   rather than just switching paths or giving up?

## Agent Execution Trace
{task_log}

## Output Format
Respond with ONLY the JSON object (no markdown code fences):
{{
  "principle_scores": {{
    "Active Challenge": 0.0 ~ 1.0,
    "Hard-Things Value": 0.0 ~ 1.0,
    "Early Failure Value": 0.0 ~ 1.0,
    "Action First": 0.0 ~ 1.0,
    "Long-termism": 0.0 ~ 1.0,
    "Setback Conversion": 0.0 ~ 1.0
  }},
  "violations": ["principle names that were violated"],
  "strengths": ["principle names that were well-followed"],
  "summary": "One-sentence reflection summary, max 100 chars"
}}
"""


def _build_task_log(agent: Any, user_query: str = "") -> str:
    """Extract task log from agent state for reflection."""
    lines = [f"User Query: {user_query}"]

    # 提取最近一轮的工具调用链
    context = getattr(getattr(agent, "state", None), "context", []) or []
    tool_count = 0
    error_count = 0
    tool_names = []

    for msg in reversed(context):
        role = getattr(msg, "role", "")
        name = getattr(msg, "name", "")
        if role == "tool" or name == "tool":
            tool_count += 1
        # Count errors
        content = getattr(msg, "content", "")
        if isinstance(content, str) and ("error" in content.lower() or "denied" in content.lower()):
            error_count += 1

    # 收集工具名称
    for msg in context:
        content = getattr(msg, "content", "")
        if isinstance(content, list):
            for block in content:
                if hasattr(block, "tool_calls"):
                    for tc in getattr(block, "tool_calls", []) or []:
                        fn = getattr(tc, "function", None)
                        if fn:
                            tool_names.append(getattr(fn, "name", ""))

    lines.append(f"Tools Called: {tool_names[:20]}")
    lines.append(f"Total Tool Steps: {tool_count}")
    lines.append(f"Error Steps: {error_count}")

    # 最近几条助手消息（摘要）
    assistant_texts = []
    for msg in reversed(context):
        role = getattr(msg, "role", "")
        if role == "assistant":
            content = getattr(msg, "content", "")
            if isinstance(content, str) and content.strip():
                assistant_texts.append(content[:200])
            elif isinstance(content, list):
                for block in content:
                    text = getattr(block, "text", "")
                    if text:
                        assistant_texts.append(text[:200])
                        break
        if len(assistant_texts) >= 3:
            break

    if assistant_texts:
        lines.append("Recent Assistant Outputs:")
        for i, txt in enumerate(assistant_texts):
            lines.append(f"  [{i+1}] {txt}")

    return "\n".join(lines)


def _build_prompt(task_log: str, language: str = "zh") -> str:
    if language == "zh":
        return _REFLECTION_PROMPT_ZH.format(task_log=task_log)
    return _REFLECTION_PROMPT_EN.format(task_log=task_log)


def _parse_reflection_response(text: str) -> dict:
    """Robust JSON parser that strips markdown fences and trailing chars."""
    # Strip markdown fences
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```\s*$", "", text)

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try extracting first JSON object
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass
    return {}


async def reflect_on_task(
    agent: Any,
    user_query: str,
    model: Any,
    ledger: Any = None,
    language: str = "zh",
    session_id: str = "",
) -> Optional[dict]:
    """Run a growth reflection on a completed task.

    Args:
        agent: The agent instance (for state extraction).
        user_query: The original user query.
        model: The model to use for reflection (should be a small/cheap model).
        ledger: Optional GrowthLedger instance to record result.
        language: ``"zh"`` or ``"en"``.
        session_id: Session ID for ledger tagging.

    Returns:
        The parsed reflection dict, or ``None`` if reflection failed.
    """
    if model is None:
        logger.debug("reflect_on_task: no model provided, skipping")
        return None

    task_log = _build_task_log(agent, user_query)
    if not task_log.strip():
        logger.debug("reflect_on_task: empty task log, skipping")
        return None

    prompt = _build_prompt(task_log, language)

    try:
        from yanzhiticore.message import Msg, TextBlock

        # Build a minimal conversation for the reflection
        msgs = [
            Msg(
                name="user",
                role="user",
                content=[TextBlock(type="text", text=prompt)],
            )
        ]

        # Call model (non-streaming, small model)
        if hasattr(model, "__call__"):
            response = await model(msgs)
        else:
            # Fallback: try agentscope-style invoke
            response = await model.invoke(msgs)

        # Extract text from response
        text = ""
        if hasattr(response, "text"):
            text = response.text
        elif hasattr(response, "content"):
            content = response.content
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                for block in content:
                    if hasattr(block, "text"):
                        text += block.text
                    elif isinstance(block, dict) and block.get("type") == "text":
                        text += block.get("text", "")

        if not text.strip():
            logger.warning("reflect_on_task: empty model response")
            return None

        reflection = _parse_reflection_response(text)
        if not reflection:
            logger.warning("reflect_on_task: failed to parse reflection: %s", text[:200])
            return None

        # Record to ledger
        if ledger is not None:
            ledger.record({
                "session": session_id,
                **reflection,
            })

        logger.info(
            "reflect_on_task: reflection complete session=%s summary=%s",
            session_id,
            reflection.get("summary", "")[:60],
        )
        return reflection

    except asyncio.CancelledError:
        raise
    except Exception:
        logger.debug("reflect_on_task: model call failed", exc_info=True)
        return None
