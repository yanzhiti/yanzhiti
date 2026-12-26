"""MindSchema / schema learning (MindMemOS-inspired).

``SchemaLearner`` runs at the end of a ``dream`` cycle. It scans the agent's
daily/digest memory markdown, extracts *frequently recurring patterns*
(user preferences, repeated workflows, stable project facts) and writes them
into a structured ``schema.md``. At retrieval time :meth:`SchemaLearner.search`
matches the query against the schema index first, so structured patterns are
preferred over raw episodic memory.

The extraction is intentionally heuristic and dependency-free (no extra LLM
calls required) so it can run inside the existing dream cron without blowing up
token cost. A single optional LLM refinement step can be plugged in later.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from .ontology import OntologyStore

logger = logging.getLogger(__name__)


_PREFERENCE_RE = re.compile(
    r"(?:用户|user|我)\s*((?:不|没|非)?(?:偏好|喜欢|倾向于|习惯|希望|要求|总是|一般|通常))\s*([^。\n]{2,40})",
    re.IGNORECASE,
)
_WORKFLOW_RE = re.compile(
    r"(?:每次|每当|一般流程|步骤|流程|通常先|然后)\s*([^。\n]{4,60})",
    re.IGNORECASE,
)
# Candidate "stable fact" lines: short statements with a subject + verb.
_FACT_RE = re.compile(r"^[\-\*]?\s*(.{6,80})$", re.MULTILINE)

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "的", "了", "和", "与", "在", "是", "我", "你", "他", "她", "它", "我们",
}


class SchemaLearner:
    """Learns and stores recurring memory schemas for one agent/workspace."""

    def __init__(
        self,
        working_dir: str | Path,
        expert_cfg: Optional[Any] = None,
    ) -> None:
        self._dir = Path(working_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._schema_path = self._dir / "schema.md"
        self._expert = expert_cfg
        # 本体论置信库（仅在开启 ontology_prune 时使用）。
        self._ontology: Optional[OntologyStore] = None
        if expert_cfg is not None and getattr(expert_cfg, "enable_ontology_prune", False):
            store_path = getattr(expert_cfg, "ontology_store_path", None)
            if store_path is None:
                store_path = str(self._dir / "ontology.json")
            self._ontology = OntologyStore(path=store_path)

    # -- learning ----------------------------------------------------------
    def learn(self, memory_root: str | Path) -> int:
        """Scan ``memory_root`` markdown and append new patterns to schema.md.

        Returns the number of new patterns learned.
        """
        memory_root = Path(memory_root).expanduser().resolve()
        texts: list[str] = []
        if memory_root.exists():
            for md in memory_root.rglob("*.md"):
                try:
                    texts.append(md.read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    continue
        new_count = self._merge_patterns(self._extract(texts))
        # 反思期矛盾检测（开启时）：扫描已学到模式，写矛盾报告供人工/策略消费。
        if self._expert is not None and getattr(
            self._expert, "enable_reflection_contradiction", False
        ):
            try:
                from ..reflection import detect_contradictions

                patterns = [p for _, p in self._load()]
                report = detect_contradictions(patterns)
                if report.has_conflict:
                    self._write_contradiction_report(report.summary())
            except Exception as exc:  # 反思不应阻断 dream
                logger.warning("reflection contradiction detect failed: %s", exc)
        return new_count

    def report_pattern_feedback(self, category: str, pattern: str, positive: bool) -> None:
        """外部（如用户纠正/工具结果）反馈 → 更新本体置信。"""
        if self._ontology is not None:
            self._ontology.report_feedback(category, pattern, positive)

    def _write_contradiction_report(self, text: str) -> None:
        out = self._dir / "reflection_contradictions.log"
        try:
            with out.open("a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass

    def _extract(self, texts: list[str]) -> list[tuple[str, str]]:
        """Return list of (category, pattern) tuples."""
        patterns: list[tuple[str, str]] = []
        for text in texts:
            for m in _PREFERENCE_RE.finditer(text):
                # group(1) 含极性动词+可选否定（如"喜欢"/"不喜欢"），group(2) 为内容；
                # 保留极性词以便后续反思期能检测"喜欢 X" vs "不喜欢 X"矛盾。
                pol = m.group(1) or ""
                patterns.append(("preference", (pol + m.group(2)).strip()))
            for m in _WORKFLOW_RE.finditer(text):
                patterns.append(("workflow", m.group(1).strip()))
            for m in _FACT_RE.finditer(text):
                fact = m.group(1).strip()
                if 8 <= len(fact) <= 80 and any(
                    kw in fact
                    for kw in ("项目", "系统", "配置", "账号", "端口", "地址", "project")
                ):
                    patterns.append(("fact", fact))
        return patterns

    def _merge_patterns(self, patterns: list[tuple[str, str]]) -> int:
        existing = self._load()
        existing_keys = {(c, p) for c, p in existing}
        counter = Counter(patterns)
        new_count = 0
        for (cat, pat), freq in counter.most_common():
            key = (cat, pat)
            if key in existing_keys:
                continue
            if freq < 1:
                continue
            existing.append((cat, pat))
            existing_keys.add(key)
            new_count += 1
            # 新学到的模式登记进本体论置信库（首次视为正向观察）。
            if self._ontology is not None:
                self._ontology.add(cat, pat)
        if new_count:
            self._save(existing)
        return new_count

    # -- retrieval ---------------------------------------------------------
    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        """Keyword-overlap match against learned schema patterns."""
        existing = self._load()
        q_tokens = self._tokenize(query)
        if not q_tokens:
            return []
        scored: list[tuple[float, dict[str, Any]]] = []
        for cat, pat in existing:
            p_tokens = self._tokenize(pat)
            overlap = len(q_tokens & p_tokens)
            if overlap == 0:
                continue
            score = overlap / max(1.0, len(q_tokens))
            scored.append(
                (score, {"pattern": pat, "category": cat, "score": score})
            )
        scored.sort(key=lambda x: x[0], reverse=True)
        results = [item for _, item in scored[:top_k]]
        for r in results:
            r.setdefault("metadata", {})
            r["metadata"]["schema"] = True
        return results

    # -- persistence -------------------------------------------------------
    def _load(self) -> list[tuple[str, str]]:
        if not self._schema_path.exists():
            return []
        out: list[tuple[str, str]] = []
        cur_cat = ""
        for line in self._schema_path.read_text(
            encoding="utf-8", errors="ignore"
        ).splitlines():
            m = re.match(r"^#+\s*(\w+)", line)
            if m:
                cur_cat = m.group(1).lower()
                continue
            if line.strip().startswith("- "):
                out.append((cur_cat, line.strip()[2:].strip()))
        return out

    def _save(self, patterns: list[tuple[str, str]]) -> None:
        by_cat: dict[str, list[str]] = {}
        for cat, pat in patterns:
            by_cat.setdefault(cat, []).append(pat)
        lines = ["# MindSchema (learned memory patterns)", ""]
        for cat, pats in by_cat.items():
            lines.append(f"## {cat}")
            for p in pats:
                lines.append(f"- {p}")
            lines.append("")
        self._schema_path.write_text("\n".join(lines), encoding="utf-8")

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        # Latin/alnum words.
        toks = re.findall(r"[a-z0-9_]{2,}", text.lower())
        # Chinese: character-level unigrams + bigrams (no word boundaries).
        han = re.findall(r"[\u4e00-\u9fff]+", text)
        for seg in han:
            for ch in seg:
                if ch not in _STOPWORDS:
                    toks.append(ch)
            for i in range(len(seg) - 1):
                toks.append(seg[i : i + 2])
        return {t for t in toks if t not in _STOPWORDS}
