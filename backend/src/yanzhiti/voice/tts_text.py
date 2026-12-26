# -*- coding: utf-8 -*-
"""TTS text preparation — turn assistant markdown into speakable prose.

The chat renders markdown full of fenced code blocks, tables, URLs and
symbols. Reading those aloud is useless (especially for programming
answers), so this module strips everything that is not natural prose and
keeps the explanations around the code — usually the most valuable part.
"""

from __future__ import annotations

import re

__all__ = [
    "extract_speakable_text",
    "truncate_for_speech",
    "prepare_speech_text",
]

_FENCED_CODE_RE = re.compile(r"```.*?```", re.DOTALL)
_TILDE_CODE_RE = re.compile(r"~~~.*?~~~", re.DOTALL)
_INDENTED_CODE_LINE_RE = re.compile(r"^\s{4,}\S")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL_RE = re.compile(r"(?:https?|ftp)://\S+")
_HTML_RE = re.compile(r"<[^>]+>")
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]*$")
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+")
_LIST_RE = re.compile(r"^\s{0,3}(?:[-*+]|\d+[.)])\s+")
_BLOCKQUOTE_RE = re.compile(r"^\s{0,3}>\s?")
_EMPH_RE = re.compile(r"[*_~]{1,3}")
_EMOJI_RE = re.compile(
    "[\U0001f000-\U0001faff\U00002600-\U000027bf\U0000fe00-\U0000fe0f"
    "\U0001f900-\U0001f9ff\U00002700-\U000027bf]+",
)
# Long ASCII-ish tokens are identifiers/paths/base64 — not readable.
# ASCII-only so continuous CJK prose (which has no spaces) survives.
_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9_./\\+~=-]{28,}")
_SENTENCE_BOUND_RE = re.compile(r"[。！？!?；;…]")

_DEFAULT_MAX_CHARS = 800


def extract_speakable_text(markdown: str) -> str:
    """Return the prose worth reading aloud from a markdown message."""
    if not markdown:
        return ""
    text = _FENCED_CODE_RE.sub(" ", markdown)
    text = _TILDE_CODE_RE.sub(" ", text)

    kept_lines: list[str] = []
    for line in text.splitlines():
        if _TABLE_ROW_RE.match(line) or _TABLE_SEP_RE.match(line):
            continue
        if _INDENTED_CODE_LINE_RE.match(line):
            continue
        line = _HEADING_RE.sub("", line)
        line = _LIST_RE.sub("", line)
        line = _BLOCKQUOTE_RE.sub("", line)
        line = _IMAGE_RE.sub(" ", line)
        line = _LINK_RE.sub(r"\1", line)
        line = _URL_RE.sub(" ", line)
        line = _INLINE_CODE_RE.sub(" ", line)
        line = _HTML_RE.sub(" ", line)
        line = _EMPH_RE.sub("", line)
        line = _LONG_TOKEN_RE.sub(" ", line)
        if line.strip():
            kept_lines.append(line.strip())

    joined = " ".join(kept_lines)
    joined = _EMOJI_RE.sub(" ", joined)
    joined = re.sub(r"\s+", " ", joined).strip()
    return joined


def truncate_for_speech(
    text: str,
    max_chars: int = _DEFAULT_MAX_CHARS,
) -> tuple[str, bool]:
    """Cut *text* at a sentence boundary under ``max_chars``.

    Returns ``(text, truncated)``.
    """
    if len(text) <= max_chars:
        return text, False
    head = text[:max_chars]
    best = -1
    for m in _SENTENCE_BOUND_RE.finditer(head):
        best = m.end()
    if best >= max_chars // 2:
        return head[:best].strip(), True
    return head.strip(), True


def prepare_speech_text(
    markdown: str,
    max_chars: int = _DEFAULT_MAX_CHARS,
) -> dict:
    """Full pipeline: markdown → filtered, truncated speakable text.

    Returns a dict with ``text``, ``truncated``, ``has_speech``,
    ``original_chars`` and ``speakable_chars``.
    """
    speakable = extract_speakable_text(markdown or "")
    truncated = False
    if speakable:
        speakable, truncated = truncate_for_speech(speakable, max_chars)
    return {
        "text": speakable,
        "truncated": truncated,
        "has_speech": bool(speakable),
        "original_chars": len(markdown or ""),
        "speakable_chars": len(speakable),
    }
