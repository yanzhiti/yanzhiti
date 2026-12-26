# -*- coding: utf-8 -*-
"""File parsers for the knowledge import wizard (SPEC F1).

Three input families in v0.1:
- CSV exports (chat archives, product sheets) — header auto-detection
- txt dialogue dumps (客户:/客服: prefixes)
- markdown FAQ docs (headings or Q:/A: markers)

All parsers yield flat ``Segment`` items; pairing happens downstream.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence

_CUSTOMER_MARKERS = ("客户", "顾客", "用户", "买家", "买家说", "问")
_AGENT_MARKERS = ("客服", "坐席", "人工", "回复", "答", "销售")

_SPEAKER_RE = re.compile(r"^\s*([^:：]{1,6})[:：]\s*(.*)$")

_MD_HEADING_RE = re.compile(r"^#{1,4}\s+(.+)$")


@dataclass
class Segment:
    """One utterance (dialogue) or one raw QA block (FAQ)."""

    kind: str  # "customer" | "agent" | "faq"
    text: str
    source: str


def detect_type(filename: str, content: str) -> str:
    name = filename.lower()
    if name.endswith(".csv"):
        return "csv"
    if name.endswith(".md") or name.endswith(".markdown"):
        return "md_faq"
    if _looks_like_dialogue(content):
        return "txt_dialogue"
    if _looks_like_faq(content):
        return "md_faq"
    return "txt_dialogue"


def _looks_like_dialogue(content: str) -> bool:
    lines = [ln for ln in content.splitlines() if ln.strip()][:50]
    marked = sum(1 for ln in lines if _speaker_of(ln) is not None)
    return len(lines) > 1 and marked >= len(lines) * 0.5


def _looks_like_faq(content: str) -> bool:
    return bool(_MD_HEADING_RE.search(content)) or bool(
        re.search(r"^\s*Q\s*[:：]", content, re.MULTILINE)
    )


def _speaker_of(line: str) -> str | None:
    m = _SPEAKER_RE.match(line)
    if not m:
        return None
    speaker = m.group(1).strip()
    for marker in _CUSTOMER_MARKERS:
        if marker in speaker:
            return "customer"
    for marker in _AGENT_MARKERS:
        if marker in speaker:
            return "agent"
    return None


def parse_content(filename: str, content: str) -> List[Segment]:
    ftype = detect_type(filename, content)
    if ftype == "csv":
        return _parse_csv(content)
    if ftype == "md_faq":
        return _parse_md_faq(content)
    return _parse_txt_dialogue(content, filename)


def parse_path(path: Path) -> List[Segment]:
    content = path.read_text(encoding="utf-8-sig", errors="replace")
    return parse_content(path.name, content)


def _parse_csv(content: str) -> List[Segment]:
    reader = csv.reader(io.StringIO(content))
    rows = [row for row in reader if any(cell.strip() for cell in row)]
    if not rows:
        return []
    header = [cell.strip().lower() for cell in rows[0]]
    qi, ai = _find_qa_columns(header)
    segments: List[Segment] = []
    start = 1
    if qi is None:
        qi, ai, start = 0, 1, 0
        if len(rows[0]) < 2:
            qi, ai = 0, -1
    for idx, row in enumerate(rows[start:], start=start + 1):
        q = row[qi].strip() if qi >= 0 and qi < len(row) else ""
        a = row[ai].strip() if 0 <= ai < len(row) else ""
        if q:
            segments.append(Segment("customer", q, f"csv#row{idx}"))
        if a:
            segments.append(Segment("agent", a, f"csv#row{idx}"))
    return segments


def _find_qa_columns(header: Sequence[str]) -> tuple[int | None, int]:
    q_names = ("问", "问题", "question", "q", "客户问题", "标题")
    a_names = (
        "答",
        "答案",
        "回答",
        "answer",
        "a",
        "回复",
        "客服回复",
        "标准答案",
        "reply",
    )
    qi = next((header.index(h) for h in q_names if h in header), None)
    ai = next((header.index(h) for h in a_names if h in header), None)
    return qi, ai if ai is not None else -1


def _parse_txt_dialogue(content: str, filename: str) -> List[Segment]:
    segments: List[Segment] = []
    current_speaker: str | None = None
    buffer: List[str] = []

    def flush(line_no: int) -> None:
        if current_speaker and buffer:
            segments.append(
                Segment(current_speaker, " ".join(buffer), f"{filename}#line{line_no}")
            )

    for line_no, line in enumerate(content.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        speaker = _speaker_of(stripped)
        if speaker is not None:
            flush(line_no)
            current_speaker = speaker
            buffer = [_SPEAKER_RE.match(stripped).group(2).strip()]  # type: ignore[union-attr]
        elif current_speaker is not None:
            buffer.append(stripped)
        else:
            current_speaker, buffer = "customer", [stripped]
    flush(len(content.splitlines()))
    return segments


def _parse_md_faq(content: str) -> List[Segment]:
    segments: List[Segment] = []
    question = ""
    answer_lines: List[str] = []
    line_no = 0

    def flush() -> None:
        if question:
            answer = "\n".join(answer_lines).strip()
            segments.append(Segment("faq", f"{question}\n{answer}", f"md#{line_no}"))

    for line_no, line in enumerate(content.splitlines(), start=1):
        heading = _MD_HEADING_RE.match(line)
        qa_marker = re.match(r"^\s*(?:Q|问)\s*[:：]\s*(.+)$", line)
        ans_marker = re.match(r"^\s*(?:A|答)\s*[:：]?\s*(.*)$", line)
        if heading or qa_marker:
            flush()
            question = (heading.group(1) if heading else qa_marker.group(1)).strip()  # type: ignore[union-attr]
            answer_lines = []
        elif ans_marker and question:
            answer_lines.append(ans_marker.group(1))
        elif question and line.strip():
            answer_lines.append(line.rstrip())
    flush()
    return segments
