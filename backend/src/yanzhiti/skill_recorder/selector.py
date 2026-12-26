# -*- coding: utf-8 -*-
"""Stable selector scoring and sensitive-value masking.

The collector (browser page script or console hook) proposes several selector
candidates for the clicked element.  This module ranks them so the generated
skill stays stable across page re-renders, and it strips values that must
never be persisted.
"""

from __future__ import annotations

import re


# CSS-in-JS / build-tool generated class names that change between builds.
_RANDOM_CLASS_PATTERNS = (
    re.compile(r"^css-[a-z0-9]+$", re.IGNORECASE),
    re.compile(r"^sc-[a-zA-Z0-9]{5,}$"),
    re.compile(r"^_[a-zA-Z0-9]{5,}$"),
    re.compile(r"^[a-z]+-[a-z0-9]{6,}$", re.IGNORECASE),
    re.compile(r"^[a-zA-Z0-9]{8,}$"),
    re.compile(r"^jsx-\d+$"),
    re.compile(r"^ant-[a-z-]+-[a-z0-9]{6,}$"),
)

# Attributes that identify an element reliably, best first.
_TEST_ID_ATTRS = ("data-testid", "data-test-id", "data-test", "data-cy")

# Random-looking id values (framework generated) must not be trusted.
_RANDOM_ID_PATTERNS = (
    re.compile(r"^[a-f0-9]{8,}$", re.IGNORECASE),
    re.compile(r"^(rc|ant|mui|radix)[-_]", re.IGNORECASE),
    re.compile(r"^:r[a-z0-9]+:$", re.IGNORECASE),
    re.compile(r"\d{5,}$"),
)

_SENSITIVE_NAME_PATTERN = re.compile(
    r"pass|pwd|token|secret|api[_-]?key|apikey|credit|card|cvv|cvc|"
    r"id[_-]?card|idcard|ssn|phone|mobile|email|auth|session|cookie|"
    r"otp|verif|captcha|私钥|密码|验证码|身份证|手机号|银行卡",
    re.IGNORECASE,
)

MAX_VALUE_LENGTH = 200
MASK_PLACEHOLDER = "***"


def is_random_class(name: str) -> bool:
    """Return True when *name* looks machine generated."""
    if not name:
        return True
    return any(p.match(name) for p in _RANDOM_CLASS_PATTERNS)


def is_random_id(value: str) -> bool:
    """Return True when an element id looks machine generated."""
    if not value:
        return True
    return any(p.search(value) for p in _RANDOM_ID_PATTERNS)


def score_selector(selector: str) -> int:
    """Score a selector candidate. Higher is more stable.

    Args:
        selector: A CSS / role / text selector string.

    Returns:
        Stability score; ``-1`` means the candidate should be discarded.
    """
    if not selector or not selector.strip():
        return -1

    sel = selector.strip()

    for attr in _TEST_ID_ATTRS:
        if f"[{attr}=" in sel:
            return 100

    if sel.startswith("#"):
        return -1 if is_random_id(sel[1:]) else 90

    if sel.startswith("role="):
        return 80 if "[name=" in sel else 55

    if re.search(r"\[name=", sel):
        return 70

    if sel.startswith("text=") or sel.startswith("text#"):
        inner = sel.split("=", 1)[-1].strip("\"'")
        # Very long or numeric-only text is volatile.
        if not inner or len(inner) > 40 or inner.isdigit():
            return 20
        return 60

    if sel.startswith("[aria-label="):
        return 75

    # Plain CSS path: penalise depth and random class names.
    parts = [p for p in re.split(r"\s*>\s*|\s+", sel) if p]
    if any(is_random_class(c) for c in re.findall(r"\.([\w-]+)", sel)):
        return 5
    depth = len(parts)
    if depth > 4:
        return 5
    return max(10, 45 - (depth - 1) * 10)


def pick_best_selector(candidates: list[str]) -> str:
    """Return the most stable selector from *candidates*.

    Args:
        candidates: Selector strings proposed by the collector.

    Returns:
        The highest scoring selector, or an empty string when none is usable.
    """
    best = ""
    best_score = 0
    for candidate in candidates or []:
        score = score_selector(candidate)
        if score > best_score:
            best_score = score
            best = candidate.strip()
    return best


def rank_selectors(candidates: list[str]) -> list[str]:
    """Return usable candidates ordered from most to least stable."""
    scored = [
        (score_selector(c), c.strip())
        for c in (candidates or [])
        if c and c.strip()
    ]
    usable = [(s, c) for s, c in scored if s > 0]
    usable.sort(key=lambda item: (-item[0], len(item[1])))
    seen: set[str] = set()
    ordered: list[str] = []
    for _, candidate in usable:
        if candidate not in seen:
            seen.add(candidate)
            ordered.append(candidate)
    return ordered


def is_sensitive_field(
    name: str = "",
    field_type: str = "",
    label: str = "",
    selector: str = "",
) -> bool:
    """Return True when the field must never have its value recorded."""
    if (field_type or "").strip().lower() == "password":
        return True
    haystack = " ".join([name or "", label or "", selector or ""])
    return bool(_SENSITIVE_NAME_PATTERN.search(haystack))


def mask_value(
    value: str,
    name: str = "",
    field_type: str = "",
    label: str = "",
    selector: str = "",
) -> tuple[str, bool]:
    """Mask and truncate a captured input value.

    Args:
        value: Raw captured value.
        name: Element ``name`` attribute.
        field_type: Element ``type`` attribute.
        label: Human readable label of the element.
        selector: Selector of the element.

    Returns:
        Tuple of ``(safe_value, was_masked)``.
    """
    if is_sensitive_field(name, field_type, label, selector):
        return MASK_PLACEHOLDER, True
    if value is None:
        return "", False
    text = str(value)
    if len(text) > MAX_VALUE_LENGTH:
        return text[:MAX_VALUE_LENGTH] + "…", False
    return text, False
