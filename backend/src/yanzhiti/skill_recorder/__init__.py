# -*- coding: utf-8 -*-
"""Skill recorder: turn a demonstration into a reusable SKILL.md.

The user performs a task once, either inside the console or in an embedded
browser.  The recorder captures the interactions, denoises them, asks the
configured model to rebuild the intent, and renders a SKILL.md that plugs
straight into the existing skill system.
"""

from .analyzer import apply_analysis, build_user_prompt, parse_analysis
from .denoise import build_timeline_text, denoise
from .models import (
    DraftStep,
    RecordedEvent,
    RecordingSession,
    SkillParam,
)
from .renderer import (
    build_fallback_markdown,
    render_skill_markdown,
    slugify,
)
from .selector import mask_value, pick_best_selector, score_selector


__all__ = [
    "DraftStep",
    "RecordedEvent",
    "RecordingSession",
    "SkillParam",
    "apply_analysis",
    "build_fallback_markdown",
    "build_timeline_text",
    "build_user_prompt",
    "denoise",
    "mask_value",
    "parse_analysis",
    "pick_best_selector",
    "render_skill_markdown",
    "score_selector",
    "slugify",
]
