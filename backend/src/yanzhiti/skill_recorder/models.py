# -*- coding: utf-8 -*-
"""Data models for the skill recorder.

The recorder captures a user's demonstration of a task (either inside the
YanZhiTi console or in an embedded browser) and turns it into a SKILL.md.
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


# Retention window for recording sessions (30 days).
DEFAULT_TTL_SECONDS = 30 * 24 * 3600


EventKind = Literal[
    "click",
    "input",
    "submit",
    "navigate",
    "keypress",
    "select",
    "note",
    "xhr",
    "screenshot",
]

EventSource = Literal["console", "browser"]

SessionStatus = Literal[
    "recording",
    "stopped",
    "analyzing",
    "analyzed",
    "failed",
]

StepKind = Literal["api", "browser", "manual"]


def _new_id() -> str:
    """Return a short unique identifier."""
    return uuid.uuid4().hex


class RecordedEvent(BaseModel):
    """A single captured user interaction."""

    id: str = Field(default_factory=_new_id)
    session_id: str = ""
    seq: int = 0
    ts: float = Field(default_factory=time.time)
    source: EventSource = "console"
    kind: EventKind = "click"

    url: str = ""
    title: str = ""

    # Element locating
    selector: str = ""
    selector_candidates: list[str] = Field(default_factory=list)
    role: str = ""
    label: str = ""

    # Value (already masked by the collector when sensitive)
    value: str = ""
    value_masked: bool = False

    # XHR only
    method: str = ""
    status: int = 0
    request_summary: str = ""

    # Extras
    screenshot_path: str = ""
    note: str = ""

    def describe(self) -> str:
        """Render a compact single-line description for the LLM prompt."""
        target = self.label or self.selector or self.url or ""
        if self.kind == "note":
            return f"[用户备注] {self.note}"
        if self.kind == "navigate":
            return f"打开页面 {self.url}".strip()
        if self.kind == "xhr":
            return (
                f"网络请求 {self.method} {self.url} -> {self.status} "
                f"{self.request_summary}"
            ).strip()
        if self.kind == "input":
            value = "***" if self.value_masked else self.value
            return f"在「{target}」输入 {value}".strip()
        if self.kind == "select":
            return f"在「{target}」选择 {self.value}".strip()
        if self.kind == "keypress":
            return f"在「{target}」按下 {self.value}".strip()
        if self.kind == "submit":
            return f"提交表单「{target}」".strip()
        if self.kind == "screenshot":
            return "截图"
        return f"点击「{target}」".strip()


class DraftStep(BaseModel):
    """A human-readable step shown to the user for review."""

    id: str = Field(default_factory=_new_id)
    order: int = 0
    title: str = ""
    detail: str = ""
    kind: StepKind = "browser"
    tool: str = ""
    tool_args: dict[str, Any] = Field(default_factory=dict)
    params: list[dict[str, Any]] = Field(default_factory=list)
    source_event_ids: list[str] = Field(default_factory=list)
    screenshot_path: str = ""
    enabled: bool = True


class SkillParam(BaseModel):
    """A parameter extracted from the demonstration."""

    name: str = ""
    desc: str = ""
    example: str = ""


class RecordingSession(BaseModel):
    """A recording session and its analysis result."""

    id: str = Field(default_factory=_new_id)
    name: str = ""
    status: SessionStatus = "recording"
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    expires_at: float = Field(
        default_factory=lambda: time.time() + DEFAULT_TTL_SECONDS,
    )

    event_count: int = 0
    masked_field_count: int = 0
    browser_page_id: str = ""
    browser_started: bool = False

    intent: str = ""
    params: list[SkillParam] = Field(default_factory=list)
    draft_steps: list[DraftStep] = Field(default_factory=list)
    skill_markdown: str = ""
    analysis_fallback: bool = False
    error: str = ""

    def touch(self) -> None:
        """Refresh the update timestamp."""
        self.updated_at = time.time()

    def is_expired(self, now: float | None = None) -> bool:
        """Return True when the session outlived its retention window."""
        return (now or time.time()) >= self.expires_at
