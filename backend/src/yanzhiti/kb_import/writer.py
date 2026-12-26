# -*- coding: utf-8 -*-
"""Knowledge pack writer (SPEC F5).

Writes reviewed QA entries into the knowledge-pack directory layout that
commercial-kit/05 defines, in git-diff-friendly markdown:

    WORKING_DIR/knowledge-pack/<pack>/
        知识条目/<category>.md
        测试集/标准问答.md

Duplicate questions inside a category file are skipped on re-commit.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from pathlib import Path
from typing import Dict, List

from .extractor import CandidateQA

logger = logging.getLogger(__name__)

_ENTRY_TEMPLATE = """\
## {index:03d} {question_short}

Q: {question}
标准答案: {answer}
边界说明: {boundary}
来源: {source}
更新日期: {today}
置信度: {confidence}

"""

_TEST_CASE_TEMPLATE = "- Q: {question}\n  期望A(要点): {answer}\n"


def pack_root(pack: str) -> Path:
    from yanzhiti.constant import WORKING_DIR

    safe = re.sub(r'[\\/:*?"<>|]+', "_", pack).strip() or "default"
    return Path(WORKING_DIR) / "knowledge-pack" / safe


def commit_entries(
    entries: List[CandidateQA],
    pack: str = "default",
) -> Dict[str, object]:
    """Append entries to the pack. Returns summary with written paths."""
    root = pack_root(pack)
    kb_dir = root / "知识条目"
    test_dir = root / "测试集"
    kb_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)

    today = date.today().isoformat()
    by_category: Dict[str, List[CandidateQA]] = {}
    for e in entries:
        by_category.setdefault(e.category or "通用", []).append(e)

    written_files: List[str] = []
    committed = 0
    skipped_dupe = 0

    for category, items in by_category.items():
        target = kb_dir / f"{_safe_name(category)}.md"
        existing = _existing_questions(target)
        next_index = _next_index(target)
        chunks: List[str] = []
        for item in items:
            norm = re.sub(r"\s+", "", item.question)
            if not norm or norm in existing:
                skipped_dupe += 1
                continue
            existing.add(norm)
            question_short = item.question[:24]
            chunks.append(
                _ENTRY_TEMPLATE.format(
                    index=next_index,
                    question_short=question_short,
                    question=item.question,
                    answer=item.answer.replace("\n", " "),
                    boundary=item.boundary or "无",
                    source=item.source or "手动录入",
                    today=today,
                    confidence=item.confidence,
                )
            )
            next_index += 1
            committed += 1
        if chunks:
            with target.open("a", encoding="utf-8") as fh:
                fh.write("".join(chunks))
            written_files.append(str(target))

    test_target = test_dir / "标准问答.md"
    test_lines: List[str] = []
    seen_tests = _existing_test_questions(test_target)
    for e in entries:
        norm = re.sub(r"\s+", "", e.question)
        if not norm or norm in seen_tests:
            continue
        seen_tests.add(norm)
        test_lines.append(
            _TEST_CASE_TEMPLATE.format(question=e.question, answer=e.answer)
        )
    if test_lines:
        with test_target.open("a", encoding="utf-8") as fh:
            fh.write("".join(test_lines))
        written_files.append(str(test_target))

    logger.info(
        "kb_import commit: pack=%s committed=%d dupe_skipped=%d files=%d",
        pack,
        committed,
        skipped_dupe,
        len(written_files),
    )
    return {
        "committed": committed,
        "skipped_duplicate": skipped_dupe,
        "written_files": written_files,
        "pack_root": str(root),
    }


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", name).strip() or "通用"


def _existing_questions(path: Path) -> set:
    found = set()
    if not path.exists():
        return found
    for m in re.finditer(
        r"^Q:\s*(.+)$", path.read_text(encoding="utf-8"), re.MULTILINE
    ):
        found.add(re.sub(r"\s+", "", m.group(1)))
    return found


def _existing_test_questions(path: Path) -> set:
    found = set()
    if not path.exists():
        return found
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"-\s*Q:\s*(.+)$", line.strip())
        if m:
            found.add(re.sub(r"\s+", "", m.group(1)))
    return found


def _next_index(path: Path) -> int:
    if not path.exists():
        return 1
    headings = re.findall(r"^## (\d+)", path.read_text(encoding="utf-8"), re.MULTILINE)
    return max((int(h) for h in headings), default=0) + 1
