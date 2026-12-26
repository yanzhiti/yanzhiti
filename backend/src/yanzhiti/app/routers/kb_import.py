# -*- coding: utf-8 -*-
"""Knowledge import wizard API (SPEC v0.1).

Stateless two-step flow — the client holds candidates between calls:
1. ``POST /kb-import/parse``   upload a file -> parse + mask + extract
2. ``POST /kb-import/commit``  reviewed entries -> knowledge pack on disk

Everything runs locally; no LLM call is involved in v0.1 (rule pairing).
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from ...kb_import import (
    CandidateQA,
    detect_type,
    extract_candidates,
    pack_root,
    parse_content,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/kb-import", tags=["kb-import"])

MAX_UPLOAD_BYTES = 10 * 1024 * 1024


class CommitEntry(BaseModel):
    question: str = Field(min_length=1)
    answer: str = Field(min_length=1)
    boundary: str = ""
    confidence: str = "中"
    source: str = ""
    category: str = "通用"


class CommitRequest(BaseModel):
    pack: str = "default"
    entries: List[CommitEntry]


@router.post("/parse")
async def parse_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    """Parse an uploaded export file and return reviewable QA candidates."""
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="File too large (max 10MB)")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = raw.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise HTTPException(
                status_code=400, detail="Only UTF-8 or GBK text files are supported"
            ) from exc

    filename = file.filename or "upload.txt"
    ftype = detect_type(filename, content)
    segments = parse_content(filename, content)
    candidates = extract_candidates(segments)

    return {
        "file_type": ftype,
        "total_segments": len(segments),
        "candidate_count": len(candidates),
        "candidates": [c.__dict__ for c in candidates],
    }


@router.get("/packs")
async def list_packs() -> List[str]:
    """List existing knowledge packs."""
    root = pack_root("__root_probe__").parent
    if not root.exists():
        return []
    return sorted(
        p.name for p in root.iterdir() if p.is_dir() and p.name != "__root_probe__"
    )


@router.post("/commit")
async def commit(body: CommitRequest) -> Dict[str, Any]:
    """Write human-approved entries into the knowledge pack."""
    if not body.entries:
        raise HTTPException(status_code=400, detail="No entries to commit")
    entries = [
        CandidateQA(
            question=e.question.strip(),
            answer=e.answer.strip(),
            boundary=e.boundary,
            confidence=(
                e.confidence if e.confidence in ("高", "中", "需复核") else "需复核"
            ),
            source=e.source,
            category=e.category or "通用",
        )
        for e in body.entries
    ]
    from ...kb_import import commit_entries

    return commit_entries(entries, pack=body.pack)
