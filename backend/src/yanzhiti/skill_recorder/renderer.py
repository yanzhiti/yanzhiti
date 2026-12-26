# -*- coding: utf-8 -*-
"""Render draft steps into a SKILL.md document.

The output must always be a valid SKILL.md so the existing skill drawer can
load, validate and save it without any extra code.
"""

from __future__ import annotations

import json
import re
import time

from .models import DraftStep, RecordedEvent, RecordingSession, SkillParam


_SLUG_INVALID = re.compile(r"[^a-z0-9_]+")


def slugify(name: str, fallback: str = "recorded_skill") -> str:
    """Turn a task name into a valid skill name.

    Args:
        name: Human provided task name, may contain CJK characters.
        fallback: Used when nothing usable remains.

    Returns:
        A lowercase identifier safe for the skill frontmatter.
    """
    lowered = (name or "").strip().lower().replace(" ", "_").replace("-", "_")
    slug = _SLUG_INVALID.sub("", lowered).strip("_")
    slug = re.sub(r"_{2,}", "_", slug)
    if not slug:
        return fallback
    return slug[:60]


def _format_tool_call(step: DraftStep) -> str:
    """Render a step's tool invocation as readable code."""
    if not step.tool:
        return ""
    if not step.tool_args:
        return f"{step.tool}()"
    parts: list[str] = []
    for key, value in step.tool_args.items():
        if isinstance(value, str):
            rendered = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        else:
            rendered = json.dumps(value, ensure_ascii=False)
        parts.append(f"{key}={rendered}")
    return f"{step.tool}({', '.join(parts)})"


def render_skill_markdown(
    session: RecordingSession,
    steps: list[DraftStep] | None = None,
) -> str:
    """Build the final SKILL.md text.

    Args:
        session: The analysed recording session.
        steps: Optional override of the steps to render.

    Returns:
        A complete SKILL.md document.
    """
    active = [s for s in (steps or session.draft_steps) if s.enabled]
    active.sort(key=lambda s: s.order)

    name = slugify(session.name)
    intent = (session.intent or session.name or "由录制生成的技能").strip()
    description = intent.replace("\n", " ").strip()
    if len(description) > 120:
        description = description[:117] + "..."

    lines: list[str] = [
        "---",
        f"name: {name}",
        f"description: {description}",
        "---",
        "",
        "## 用途",
        intent,
        "",
    ]

    if session.params:
        lines.append("## 参数")
        for param in session.params:
            entry = f"- `{param.name}`：{param.desc or '待补充'}"
            if param.example:
                entry += f"，例如 `{param.example}`"
            lines.append(entry)
        lines.append("")

    lines.append("## 步骤")
    if active:
        for index, step in enumerate(active, start=1):
            lines.append(f"{index}. {step.title or '（未命名步骤）'}")
            if step.detail:
                lines.append(f"   - 说明：{step.detail}")
            call = _format_tool_call(step)
            if call:
                lines.append(f"   - 工具：`{call}`")
    else:
        lines.append("1. （暂无步骤，请手动补充）")
    lines.append("")

    lines.append("## 注意事项")
    stamp = time.strftime("%Y-%m-%d", time.localtime(session.created_at))
    lines.append(
        f"- 由技能录制器于 {stamp} 自动生成，"
        f"共记录 {session.event_count} 步操作。",
    )
    if session.masked_field_count:
        lines.append(
            f"- 录制过程中已屏蔽 {session.masked_field_count} 个敏感字段，"
            "运行前请确认所需凭据已配置。",
        )
    if session.analysis_fallback:
        lines.append(
            "- 自动分析未成功，以上为原始操作记录，请手动整理后再使用。",
        )
    lines.append("")

    return "\n".join(lines)


def fallback_steps(events: list[RecordedEvent]) -> list[DraftStep]:
    """Build plain steps directly from events when the LLM is unavailable.

    Args:
        events: Denoised events.

    Returns:
        One step per meaningful event, so the user always gets a draft.
    """
    steps: list[DraftStep] = []
    order = 0
    for event in events or []:
        if event.kind in ("xhr", "screenshot"):
            continue
        if event.kind == "note":
            steps.append(
                DraftStep(
                    order=order,
                    title=f"备注：{event.note}",
                    kind="manual",
                    source_event_ids=[event.id],
                    screenshot_path=event.screenshot_path,
                ),
            )
            order += 1
            continue
        steps.append(
            DraftStep(
                order=order,
                title=event.describe(),
                kind="browser",
                tool="browser_use",
                tool_args=_fallback_tool_args(event),
                source_event_ids=[event.id],
                screenshot_path=event.screenshot_path,
            ),
        )
        order += 1
    return steps


def _fallback_tool_args(event: RecordedEvent) -> dict:
    """Map a raw event to a best-effort browser_use call."""
    if event.kind == "navigate":
        return {"action": "open", "url": event.url}
    if event.kind == "input":
        return {
            "action": "type",
            "selector": event.selector,
            "text": "***" if event.value_masked else event.value,
        }
    if event.kind == "select":
        return {
            "action": "select",
            "selector": event.selector,
            "value": event.value,
        }
    if event.kind == "keypress":
        return {"action": "press", "key": event.value}
    if event.kind == "submit":
        return {"action": "click", "selector": event.selector}
    return {"action": "click", "selector": event.selector}


def build_fallback_markdown(
    session: RecordingSession,
    events: list[RecordedEvent],
) -> tuple[list[DraftStep], str]:
    """Produce a draft even when analysis failed.

    Args:
        session: The session being analysed.
        events: Denoised events.

    Returns:
        Tuple of ``(steps, markdown)``.
    """
    steps = fallback_steps(events)
    session.draft_steps = steps
    session.analysis_fallback = True
    if not session.intent:
        session.intent = session.name or "由录制生成的技能"
    markdown = render_skill_markdown(session, steps)
    return steps, markdown


def normalise_params(raw: list) -> list[SkillParam]:
    """Coerce LLM-provided parameter dicts into models."""
    result: list[SkillParam] = []
    for item in raw or []:
        if isinstance(item, str):
            result.append(SkillParam(name=item))
            continue
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        result.append(
            SkillParam(
                name=name,
                desc=str(item.get("desc") or item.get("description") or ""),
                example=str(item.get("example") or ""),
            ),
        )
    return result
