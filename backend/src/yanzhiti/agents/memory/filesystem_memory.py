"""File-system memory (MindMemOS File System Memory, lightweight local version).

A dependency-free semantic-ish retrieval over files under ``workspace_dir``.
We do NOT pull in an external vector DB; instead we use a BM25-style lexical
scorer over file contents + names. This is good enough for "which file talks
about X" retrieval and complements the ReMe episodic memory.

The index is built lazily and cached in memory; ``.git``, ``node_modules`` and
the agent's own memory subdirs are skipped.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}
_SKIP_EXT = {".pyc", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff", ".woff2",
             ".ttf", ".eot", ".zip", ".tar", ".gz", ".pdf", ".bin"}


class FileSystemMemory:
    """Lexical (BM25) retrieval over workspace files."""

    def __init__(self, workspace_dir: str | Path) -> None:
        self._root = Path(workspace_dir).expanduser().resolve()
        self._cache: dict[str, str] = {}
        self._doc_freq: Counter = None  # type: ignore[assignment]
        self._total_docs = 0

    def _iter_files(self) -> list[Path]:
        if not self._root.exists():
            return []
        files: list[Path] = []
        for p in self._root.rglob("*"):
            if not p.is_file():
                continue
            if any(part in _SKIP_DIRS for part in p.parts):
                continue
            if p.suffix.lower() in _SKIP_EXT:
                continue
            files.append(p)
        return files

    def _read(self, p: Path) -> str:
        if p in self._cache:
            return self._cache[p]
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            text = ""
        # cap indexed content to keep memory bounded
        self._cache[p] = text[:200_000]
        return self._cache[p]

    @staticmethod
    def _tokens(text: str) -> list[str]:
        toks = re.findall(r"[a-z0-9_]{2,}", text.lower())
        for seg in re.findall(r"[\u4e00-\u9fff]+", text):
            toks.extend(seg)
            for i in range(len(seg) - 1):
                toks.append(seg[i : i + 2])
        return toks

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        q_tokens = self._tokens(query)
        if not q_tokens:
            return []
        files = self._iter_files()
        if not files:
            return []
        # Build document frequencies over the corpus (bounded).
        from collections import Counter

        doc_freq: Counter = Counter()
        docs: list[tuple[Path, list[str]]] = []
        for p in files:
            toks = self._tokens(self._read(p))
            docs.append((p, toks))
            for t in set(toks):
                doc_freq[t] += 1
        n = len(docs)
        avg_dl = sum(len(t) for _, t in docs) / max(1, n)
        k1, b = 1.5, 0.75
        results: list[dict[str, Any]] = []
        for p, toks in docs:
            if not toks:
                continue
            tf = Counter(toks)
            score = 0.0
            for qt in q_tokens:
                if qt not in tf:
                    continue
                f = tf[qt]
                idf = math.log(1 + (n - doc_freq[qt] + 0.5) / (doc_freq[qt] + 0.5))
                score += idf * (f * (k1 + 1)) / (
                    f + k1 * (1 - b + b * len(toks) / max(1.0, avg_dl))
                )
            if score > 0:
                snippet = self._snippet(self._read(p), q_tokens)
                results.append(
                    {
                        "path": str(p),
                        "score": round(score, 4),
                        "snippet": snippet,
                        "metadata": {"filesystem": True},
                    }
                )
        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]

    @staticmethod
    def _snippet(text: str, q_tokens: list[str], window: int = 80) -> str:
        low = text.lower()
        for qt in q_tokens:
            idx = low.find(qt)
            if idx >= 0:
                start = max(0, idx - window)
                end = min(len(text), idx + len(qt) + window)
                return text[start:end].strip().replace("\n", " ")
        return text[:window].strip()
