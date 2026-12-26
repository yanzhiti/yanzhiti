# -*- coding: utf-8 -*-
"""Blast-radius (impact) analysis for CodeReview Graphs.

Given a set of *changed files*, compute:

* **directly affected symbols** — symbols defined in the changed files.
* **blast radius** — every symbol that can reach a changed symbol through
  call / import / inherit edges (reverse reachability via BFS).  This is the
  "explosion radius" of a change.
* **test gap** — test files / test symbols that *should* exercise the
  changed code but are not in the blast radius (i.e. missing coverage).
* **risk score** — a 0-100 heuristic combining blast-radius size and whether
  a test gap exists.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .graph_store import CodeGraph, Edge, GraphStore, Symbol

_logger = logging.getLogger(__name__)

# Heuristic: a file is a "test" if its path matches these patterns.
_TEST_RE = re.compile(
    r"(^|/)(tests?|test|spec|__tests__|e2e|t)(/|s?_[^/]*\.|\.py$|\.ts$|\.tsx$|\.js$|\.jsx$)",
    re.IGNORECASE,
)


@dataclass
class ImpactReport:
    changed_files: list[str] = field(default_factory=list)
    changed_symbols: list[str] = field(default_factory=list)
    affected_symbols: list[str] = field(default_factory=list)
    affected_files: list[str] = field(default_factory=list)
    test_gap: list[str] = field(default_factory=list)
    risk_score: int = 0

    def to_dict(self) -> dict:
        return {
            "changed_files": self.changed_files,
            "changed_symbols": self.changed_symbols,
            "affected_symbols": self.affected_symbols,
            "affected_files": sorted(set(self.affected_files)),
            "test_gap": self.test_gap,
            "risk_score": self.risk_score,
        }


def _is_test_file(file: str) -> bool:
    return bool(_TEST_RE.search(file.replace("\\", "/")))


def analyze_impact(
    store: GraphStore,
    changed_files: list[str],
    root: Optional[Path] = None,
) -> ImpactReport:
    """Compute blast radius for *changed_files* over the stored graph."""
    g = store.load_full()
    report = ImpactReport()
    report.changed_files = [str(f) for f in changed_files]

    # Normalize changed paths: the graph stores absolute file paths, but a
    # caller may pass repo-relative paths (or paths with a redundant root
    # prefix).  Build a lookup from each stored file's normalized form so we
    # match robustly regardless of how callers spell the path.
    norm_lookup: dict[str, str] = {}
    for sym in g.symbols.values():
        key = sym.file.replace("\\", "/")
        norm_lookup.setdefault(key, sym.file)
        if root is not None:
            rel = key[len(str(root).rstrip("/")) + 1:] \
                if key.startswith(str(root).rstrip("/")) else key
            norm_lookup.setdefault(rel, sym.file)

    def _resolve(changed: str) -> Optional[str]:
        c = changed.replace("\\", "/")
        if c in norm_lookup:
            return norm_lookup[c]
        # try as relative under root
        if root is not None:
            cand = str(Path(root) / changed).replace("\\", "/")
            if cand in norm_lookup:
                return norm_lookup[cand]
        return None

    # 1. Changed symbols = symbols defined in changed files.
    changed_symbols: set[str] = set()
    for f in changed_files:
        resolved = _resolve(f)
        if resolved is None:
            # Fall back to a suffix match (handles redundant root prefixes).
            suffix = "/" + f.replace("\\", "/").lstrip("/").split("src/yanzhiti/")[-1] \
                if "src/yanzhiti/" in f else "/" + f.replace("\\", "/").lstrip("/")
            for key, real in norm_lookup.items():
                if key.endswith(suffix):
                    resolved = real
                    break
        if resolved:
            for s in store.symbols_in_file(resolved):
                changed_symbols.add(s.id)
    report.changed_symbols = sorted(changed_symbols)

    # 2. Reverse reachability (blast radius): BFS over incoming edges.
    #    Build adjacency: for edge (a -> b), b can be reached from a.
    #    We want everything that *reaches* a changed symbol, so traverse
    #    predecessors: edge (src -> dst) means src depends on dst.
    incoming: dict[str, list[str]] = {}
    for e in g.edges:
        incoming.setdefault(e.dst, []).append(e.src)

    visited: set[str] = set()
    queue = list(changed_symbols)
    while queue:
        cur = queue.pop()
        if cur in visited:
            continue
        visited.add(cur)
        for pred in incoming.get(cur, []):
            if pred not in visited:
                queue.append(pred)

    # Changed symbols themselves are "affected" too.
    affected = visited
    report.affected_symbols = sorted(affected)
    report.affected_files = sorted({g.symbols[s].file for s in affected
                                    if s in g.symbols})

    # 3. Test gap: test files whose symbols are NOT in the blast radius,
    #    but whose path lives under the same changed subtree / module.
    test_gap: set[str] = set()
    changed_prefixes = {_module_prefix(f) for f in changed_files}
    for sid, sym in g.symbols.items():
        if not _is_test_file(sym.file):
            continue
        if sid in affected:
            continue  # already covered
        if any(sym.file.replace("\\", "/").startswith(p)
               for p in changed_prefixes if p):
            test_gap.add(sym.file)
    report.test_gap = sorted(test_gap)

    # 4. Risk score (0-100 heuristic).
    score = 0
    n_affected = len(affected) - len(changed_symbols)
    if n_affected > 0:
        score += min(60, int(60 * (1 - 1 / (1 + n_affected / 5))))
    if report.test_gap:
        score += min(40, 10 + 6 * len(report.test_gap))
    report.risk_score = min(100, score)
    return report


def _module_prefix(file: str) -> str:
    """Coarse prefix used to associate tests with changed modules.

    e.g. ``src/foo/bar.py`` -> ``src/foo``.
    """
    p = Path(file)
    return str(p.parent).replace("\\", "/")


def snippet_for_symbol(store: GraphStore, sid: str, root: Path) -> dict:
    """Return a compact snippet descriptor for a symbol (for MCP payload)."""
    sym = store.symbol_by_id(sid)
    if sym is None:
        return {}
    try:
        text = Path(sym.file).read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        start = max(0, sym.start_line - 1)
        end = min(len(lines), sym.end_line)
        code = "\n".join(lines[start:end])
    except OSError:
        code = ""
    return {
        "id": sym.id,
        "name": sym.name,
        "kind": sym.kind,
        "file": str(sym.file).replace(str(root) + "/", ""),
        "lines": f"{sym.start_line}-{sym.end_line}",
        "code": code[:2000],
    }
