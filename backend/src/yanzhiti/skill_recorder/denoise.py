# -*- coding: utf-8 -*-
"""Timeline denoising for recorded events.

A raw demonstration contains a lot of noise: every keystroke fires an input
event, users double click, they click on blank areas, the SPA reports the same
URL twice.  This module compresses the timeline while keeping every meaningful
action, so the LLM sees a short and clean story.
"""

from __future__ import annotations

from .models import RecordedEvent


# Two clicks on the same target within this window are the same intent.
CLICK_DEBOUNCE_SECONDS = 0.3

# An XHR fired within this window after a click belongs to that click.
XHR_ATTACH_WINDOW_SECONDS = 2.0

# Containers that carry no intent on their own.
_BLANK_TARGETS = {"body", "html", "#root", "#app", "div", ""}

_NOISE_URL_PREFIXES = (
    "about:blank",
    "chrome://",
    "devtools://",
    "chrome-extension://",
    "edge://",
)


def _is_noise_url(url: str) -> bool:
    """Return True for internal or empty pages."""
    if not url:
        return False
    lowered = url.strip().lower()
    return any(lowered.startswith(p) for p in _NOISE_URL_PREFIXES)


def _target_key(event: RecordedEvent) -> str:
    """Return the identity of the element an event acts on."""
    return event.selector or event.label or event.role or ""


def _is_blank_click(event: RecordedEvent) -> bool:
    """Return True when a click carries no identifiable target."""
    if event.kind != "click":
        return False
    if event.label.strip():
        return False
    return _target_key(event).strip().lower() in _BLANK_TARGETS


def denoise(events: list[RecordedEvent]) -> list[RecordedEvent]:
    """Compress a raw event timeline.

    The following passes run in order:

    1. drop noise pages (about:blank, devtools, ...)
    2. merge consecutive inputs on the same element, keeping the final value
    3. debounce repeated clicks on the same target
    4. drop blank clicks that changed nothing
    5. collapse consecutive navigations to the same URL
    6. attach XHR events to the action that triggered them

    Args:
        events: Raw events, any order.

    Returns:
        A new, ordered and compressed list of events.
    """
    ordered = sorted(events or [], key=lambda e: (e.seq, e.ts))

    # Pass 1 - noise pages.
    stage: list[RecordedEvent] = [
        e for e in ordered if not _is_noise_url(e.url) or e.kind == "note"
    ]

    # Pass 2 - merge consecutive inputs on the same element.
    merged: list[RecordedEvent] = []
    for event in stage:
        if (
            event.kind == "input"
            and merged
            and merged[-1].kind == "input"
            and _target_key(merged[-1]) == _target_key(event)
            and _target_key(event) != ""
        ):
            previous = merged[-1]
            previous.value = event.value
            previous.value_masked = event.value_masked or previous.value_masked
            previous.ts = event.ts
            continue
        merged.append(event)

    # Pass 3 + 4 - click debounce and blank click removal.
    clicked: list[RecordedEvent] = []
    for event in merged:
        if event.kind == "click":
            if _is_blank_click(event):
                continue
            if clicked:
                last = clicked[-1]
                same_target = _target_key(last) == _target_key(event)
                within = abs(event.ts - last.ts) <= CLICK_DEBOUNCE_SECONDS
                if last.kind == "click" and same_target and within:
                    last.ts = event.ts
                    continue
        clicked.append(event)

    # Pass 5 - collapse duplicate navigations.
    navigated: list[RecordedEvent] = []
    for event in clicked:
        if (
            event.kind == "navigate"
            and navigated
            and navigated[-1].kind == "navigate"
            and navigated[-1].url == event.url
        ):
            navigated[-1].ts = event.ts
            continue
        navigated.append(event)

    # Pass 6 - attach XHRs to the preceding action.
    result: list[RecordedEvent] = []
    for event in navigated:
        if event.kind == "xhr":
            owner = None
            for candidate in reversed(result):
                if candidate.kind in ("click", "submit", "keypress"):
                    if event.ts - candidate.ts <= XHR_ATTACH_WINDOW_SECONDS:
                        owner = candidate
                    break
            if owner is not None:
                summary = f"{event.method} {event.url} -> {event.status}"
                existing = owner.request_summary
                owner.request_summary = (
                    f"{existing}; {summary}" if existing else summary
                )
                continue
        result.append(event)

    for index, event in enumerate(result):
        event.seq = index
    return result


def build_timeline_text(events: list[RecordedEvent]) -> str:
    """Render events as a numbered plain-text timeline for the LLM.

    Args:
        events: Denoised events.

    Returns:
        A newline separated, numbered description of the demonstration.
    """
    lines: list[str] = []
    for index, event in enumerate(events or [], start=1):
        prefix = f"{index}. [{event.id}]"
        lines.append(f"{prefix} {event.describe()}")
        if event.request_summary and event.kind != "xhr":
            lines.append(f"    ↳ 触发的接口: {event.request_summary}")
    return "\n".join(lines)
