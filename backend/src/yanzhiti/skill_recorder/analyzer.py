# -*- coding: utf-8 -*-
"""Rebuild the user's intent from a recorded demonstration.

One LLM call turns the denoised timeline into an intent, a parameter list and
an ordered set of generalised steps.  Any failure degrades gracefully into a
plain draft, so the user always receives something editable.
"""

from __future__ import annotations

import json
import logging
import re

from .denoise import build_timeline_text
from .models import DraftStep, RecordedEvent, RecordingSession
from .renderer import (
    build_fallback_markdown,
    normalise_params,
    render_skill_markdown,
)


logger = logging.getLogger(__name__)


# Tools the model may choose from. Keeping this short keeps the model honest.
AVAILABLE_TOOLS = """
- browser_use(action="open", url=...)             打开网页
- browser_use(action="click", selector=...)       点击元素
- browser_use(action="type", selector=..., text=...) 输入文本
- browser_use(action="select", selector=..., value=...) 下拉选择
- browser_use(action="press", key=...)            按键
- browser_use(action="snapshot")                  读取页面内容
- http_request(method=..., url=..., body=...)     直接调用接口（更稳定，优先）
""".strip()


SYSTEM_PROMPT = """你是「操作录制分析专家」。用户演示了一遍任务，你要把原始操作记录\
还原成一个可复用的技能。

## 你的任务
1. 概括用户的**真实意图**（一句话，说清目标而不是罗列动作）。
2. 找出其中**可变的参数**（例如搜索词、日期、金额），把具体值泛化为 {{参数名}}。
3. 输出**有序步骤**。要求：
   - 步骤标题用**人话**描述，例如「在搜索框输入关键词」，不要写代码。
   - 合并琐碎操作，删掉无意义的点击，让步骤数尽量少而完整。
   - 每步选择一个工具。若该步骤记录里带有「触发的接口」，**优先**用 \
http_request 直接调接口，这比模拟点击稳定得多，此时 kind 填 "api"。
   - 其余情况用 browser_use，kind 填 "browser"。
   - 纯人工确认或备注类步骤，kind 填 "manual"，可不填 tool。
   - source_event_ids 必须来自记录中方括号里的事件 ID。

## 可用工具
{tools}

## 输出格式
只输出 JSON，不要代码块标记，不要任何解释：
{{
  "intent": "一句话意图",
  "params": [{{"name": "keyword", "desc": "搜索关键词", "example": "playwright"}}],
  "steps": [
    {{
      "title": "打开 GitHub 首页",
      "detail": "",
      "kind": "browser",
      "tool": "browser_use",
      "tool_args": {{"action": "open", "url": "https://github.com"}},
      "source_event_ids": ["abc123"]
    }}
  ]
}}"""


def build_user_prompt(
    session: RecordingSession,
    events: list[RecordedEvent],
) -> str:
    """Compose the user message describing the demonstration.

    Args:
        session: The recording session.
        events: Denoised events.

    Returns:
        The prompt text.
    """
    timeline = build_timeline_text(events)
    notes = [e.note for e in events if e.kind == "note" and e.note]
    parts = [f"任务名称：{session.name or '（未命名）'}", "", "操作记录："]
    parts.append(timeline or "（无记录）")
    if notes:
        parts.extend(["", "用户备注："])
        parts.extend(f"- {n}" for n in notes)
    return "\n".join(parts)


def _strip_code_fence(text: str) -> str:
    """Remove markdown code fences the model may have added."""
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def parse_analysis(text: str) -> dict | None:
    """Parse the model output into a dict.

    Args:
        text: Raw model output.

    Returns:
        Parsed payload, or None when the output is unusable.
    """
    cleaned = _strip_code_fence(text)
    if not cleaned:
        return None
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            payload = json.loads(match.group(0))
        except json.JSONDecodeError:
            return None
    if not isinstance(payload, dict):
        return None
    if not isinstance(payload.get("steps"), list):
        return None
    return payload


_VALID_KINDS = {"api", "browser", "manual"}


def _extract_params(text: str) -> list[dict[str, Any]]:
    """Return the ``{{name}}`` placeholders inside *text* as param dicts."""
    return [
        {"name": name, "value": ""}
        for name in re.findall(r"\{\{\s*([\w\u4e00-\u9fa5]+)\s*\}\}", text or "")
    ]


def build_steps(
    payload: dict,
    events: list[RecordedEvent],
) -> list[DraftStep]:
    """Convert parsed model output into draft steps.

    Args:
        payload: Parsed analysis payload.
        events: Denoised events, used to attach screenshots.

    Returns:
        Ordered draft steps.
    """
    shots = {e.id: e.screenshot_path for e in events if e.screenshot_path}
    steps: list[DraftStep] = []
    for index, raw in enumerate(payload.get("steps") or []):
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()
        if not title:
            continue
        kind = str(raw.get("kind") or "browser").strip()
        if kind not in _VALID_KINDS:
            kind = "browser"
        tool_args = raw.get("tool_args")
        if not isinstance(tool_args, dict):
            tool_args = {}
        source_ids = [
            str(i)
            for i in (raw.get("source_event_ids") or [])
            if isinstance(i, (str, int))
        ]
        screenshot = ""
        for event_id in source_ids:
            if event_id in shots:
                screenshot = shots[event_id]
                break
        params = _extract_params(title)
        for value in tool_args.values():
            if isinstance(value, str):
                params.extend(_extract_params(value))
        seen: dict[str, dict[str, Any]] = {}
        for param in params:
            if param["name"] not in seen:
                seen[param["name"]] = param
        steps.append(
            DraftStep(
                order=index,
                title=title,
                detail=str(raw.get("detail") or ""),
                kind=kind,  # type: ignore[arg-type]
                tool=str(raw.get("tool") or ""),
                tool_args=tool_args,
                params=list(seen.values()),
                source_event_ids=source_ids,
                screenshot_path=screenshot,
            ),
        )
    return steps


def apply_analysis(
    session: RecordingSession,
    events: list[RecordedEvent],
    payload: dict | None,
) -> str:
    """Apply the analysis to the session and render the skill.

    Falls back to a plain draft when *payload* is unusable.

    Args:
        session: Session to update in place.
        events: Denoised events.
        payload: Parsed model output, may be None.

    Returns:
        The rendered SKILL.md text.
    """
    steps = build_steps(payload, events) if payload else []
    if not steps:
        logger.warning(
            "Skill recorder analysis unusable for session %s, "
            "falling back to raw draft",
            session.id,
        )
        _, markdown = build_fallback_markdown(session, events)
        session.skill_markdown = markdown
        session.status = "analyzed"
        return markdown

    session.intent = str((payload or {}).get("intent") or session.name or "")
    session.params = normalise_params((payload or {}).get("params") or [])
    if not session.params:
        collected: list[dict[str, Any]] = []
        for step in steps:
            for param in step.params:
                collected.append({"name": param.get("name", "")})
        session.params = normalise_params(collected)
    session.draft_steps = steps
    session.analysis_fallback = False
    markdown = render_skill_markdown(session, steps)
    session.skill_markdown = markdown
    session.status = "analyzed"
    return markdown
