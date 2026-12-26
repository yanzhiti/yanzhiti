# -*- coding: utf-8 -*-
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .models import (
    IngestResult,
    LintIssue,
    LintReport,
    QueryResult,
    WikiIndex,
    WikiLog,
    WikiLogEntry,
    WikiPage,
    WikiPageType,
    WikiSchema,
)

logger = logging.getLogger(__name__)

_DEFAULT_SCHEMA = WikiSchema(
    name="src.yanzhiti.agents.xingzierai_port Wiki",
    description="Personal knowledge base maintained by LLM agents",
    conventions=[
        "One concept = one file in wiki/pages/",
        "Filenames: lowercase, hyphens, no spaces (e.g. transformer-architecture.md)",
        "Every wiki page starts with YAML frontmatter, then # Title, then summary, then body",
        "Cross-reference related pages using [[page-name]] wikilinks",
        "When sources conflict, note the conflict explicitly and cite both",
    ],
    ingest_rules=[
        "Read the new source in raw/ end to end",
        "Identify key concepts, entities, claims",
        "For each: create or update the relevant wiki page",
        "Add/update cross-references ([[wikilinks]])",
        "Update index.md",
        "Append to log.md",
    ],
    lint_rules=[
        "Every page in wiki/pages/ appears in index.md",
        "Every [[wikilink]] resolves to a real file",
        "No two pages cover the same concept",
        "Conflicting claims are flagged, not silently overwritten",
        "All source_refs point to existing raw files",
    ],
)


class WikiEngine:
    """
    Unified knowledge engine combining Karpathy's LLM Wiki 3-layer architecture
    with XINGZIERAI's RAG vector search and Knowledge Graph.

    Layer 1 (raw/): Immutable source documents
    Layer 2 (pages/): LLM-compiled wiki pages with cross-references
    Layer 3 (schema): Editorial conventions + meta strategies

    Hybrid retrieval:
    - Small wiki (<100k tokens): Direct page loading (LLM Wiki style)
    - Large wiki (>100k tokens): RAG vector search as L2 cache
    - Structural queries: Knowledge Graph traversal
    """

    def __init__(self, wiki_root: str | Path):
        self.root = Path(wiki_root)
        self.raw_dir = self.root / "raw"
        self.pages_dir = self.root / "pages"
        self.meta_dir = self.root / "meta"
        self.index_path = self.root / "index.md"
        self.log_path = self.root / "log.md"
        self.schema_path = self.root / "SCHEMA.md"

        self._pages: dict[str, WikiPage] = {}
        self._index = WikiIndex()
        self._log = WikiLog()
        self._schema = _DEFAULT_SCHEMA
        self._loaded = False

    def ensure_dirs(self) -> None:
        for d in [self.raw_dir, self.pages_dir, self.meta_dir]:
            d.mkdir(parents=True, exist_ok=True)
        if not self.index_path.exists():
            self.index_path.write_text("# Wiki Index\n", encoding="utf-8")
        if not self.log_path.exists():
            self.log_path.write_text("# Wiki Log\n", encoding="utf-8")
        if not self.schema_path.exists():
            self._save_schema()

    def load(self) -> None:
        self.ensure_dirs()
        self._load_schema()
        self._load_index()
        self._load_log()
        self._load_pages()
        self._loaded = True
        logger.info(
            f"WikiEngine loaded: {len(self._pages)} pages, "
            f"{len(self._index.entries)} index entries"
        )

    @property
    def total_tokens(self) -> int:
        return sum(p.token_count for p in self._pages.values())

    @property
    def page_count(self) -> int:
        return len(self._pages)

    def list_pages(self, page_type: Optional[WikiPageType] = None) -> list[WikiPage]:
        pages = list(self._pages.values())
        if page_type:
            pages = [p for p in pages if p.page_type == page_type]
        return sorted(pages, key=lambda p: p.title)

    def get_page(self, filename: str) -> Optional[WikiPage]:
        if not filename.endswith(".md"):
            filename += ".md"
        return self._pages.get(filename)

    def get_page_by_title(self, title: str) -> Optional[WikiPage]:
        slug = title.lower().replace(" ", "-")
        for p in self._pages.values():
            if p.filename == slug + ".md" or p.title.lower() == title.lower():
                return p
        return None

    def save_page(self, page: WikiPage) -> None:
        if not page.filename.endswith(".md"):
            page.filename += ".md"
        page.updated_at = datetime.now(timezone.utc).isoformat()
        page.token_count = max(1, len(page.body) // 4)

        self._pages[page.filename] = page
        self._save_page_file(page)
        self._update_index_for_page(page)
        self._save_index()
        self._update_backlinks(page)
        logger.debug(f"Saved wiki page: {page.filename}")

    def delete_page(self, filename: str) -> bool:
        if not filename.endswith(".md"):
            filename += ".md"
        if filename not in self._pages:
            return False

        page = self._pages.pop(filename)
        file_path = self.pages_dir / page.page_type.value / filename
        if file_path.exists():
            file_path.unlink()

        flat_path = self.pages_dir / filename
        if flat_path.exists():
            flat_path.unlink()

        self._index.entries.pop(filename, None)
        self._save_index()
        self._remove_backlinks_to(filename)
        logger.info(f"Deleted wiki page: {filename}")
        return True

    def add_raw_source(self, filename: str, content: str | bytes) -> Path:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        dest = self.raw_dir / filename
        if isinstance(content, bytes):
            dest.write_bytes(content)
        else:
            dest.write_text(content, encoding="utf-8")
        logger.info(f"Added raw source: {filename}")
        return dest

    def list_raw_sources(self) -> list[str]:
        if not self.raw_dir.exists():
            return []
        return sorted(
            f.name for f in self.raw_dir.iterdir()
            if f.is_file() and not f.name.startswith(".")
        )

    def read_raw_source(self, filename: str) -> Optional[str]:
        path = self.raw_dir / filename
        if not path.exists():
            return None
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return f"[Binary file: {filename}]"

    def get_index_markdown(self) -> str:
        return self._index.to_markdown()

    def get_log_markdown(self) -> str:
        return self._log.to_markdown()

    def append_log(self, source: str, changes: list[str]) -> None:
        entry = WikiLogEntry(
            date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            source=source,
            changes=changes,
        )
        self._log.entries.insert(0, entry)
        self._save_log()

    def get_stats(self) -> dict[str, Any]:
        type_counts: dict[str, int] = {}
        for p in self._pages.values():
            key = p.page_type.value
            type_counts[key] = type_counts.get(key, 0) + 1

        return {
            "total_pages": len(self._pages),
            "total_tokens": self.total_tokens,
            "raw_sources": len(self.list_raw_sources()),
            "index_entries": len(self._index.entries),
            "type_counts": type_counts,
            "fits_in_context": self.total_tokens < 100_000,
            "retrieval_mode": "direct" if self.total_tokens < 100_000 else "hybrid",
        }

    def search_pages(self, query: str, limit: int = 10) -> list[tuple[WikiPage, float]]:
        query_lower = query.lower()
        query_words = set(re.findall(r"\w+", query_lower))
        scored: list[tuple[WikiPage, float]] = []

        for page in self._pages.values():
            score = 0.0
            title_lower = page.title.lower()
            tags_lower = " ".join(page.tags).lower()
            body_lower = page.body.lower()
            summary_lower = page.summary.lower()

            if query_lower in title_lower:
                score += 10.0
            if query_lower in tags_lower:
                score += 8.0
            if query_lower in summary_lower:
                score += 5.0
            if query_lower in body_lower:
                score += 3.0

            title_words = set(re.findall(r"\w+", title_lower))
            tag_words = set(re.findall(r"\w+", tags_lower))
            overlap_title = len(query_words & title_words)
            overlap_tags = len(query_words & tag_words)
            overlap_body = len(query_words & set(re.findall(r"\w+", body_lower)))

            score += overlap_title * 2.0
            score += overlap_tags * 1.5
            score += overlap_body * 0.3

            if score > 0:
                scored.append((page, score))

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:limit]

    def lint(self) -> LintReport:
        report = LintReport(total_pages=len(self._pages))
        all_filenames = set(self._pages.keys())

        for filename, page in self._pages.items():
            if filename not in self._index.entries:
                report.issues.append(LintIssue(
                    severity="warning",
                    page=filename,
                    issue="Page not listed in index.md",
                    suggestion=f"Add '- [[{filename.replace('.md', '')}]]: {page.summary[:60]}' to index",
                ))

            wikilinks = re.findall(r"\[\[([^\]|]+)", page.body)
            for link in sorted(set(wikilinks)):
                link_file = link if link.endswith(".md") else link + ".md"
                if link_file not in all_filenames:
                    report.broken_links.append({"source": filename, "target": link})
                    report.issues.append(LintIssue(
                        severity="warning",
                        page=filename,
                        issue=f"Broken wikilink: [[{link}]]",
                        suggestion=f"Create page {link_file} or fix the link",
                    ))

            for src_ref in page.source_refs:
                if not (self.raw_dir / src_ref).exists():
                    report.issues.append(LintIssue(
                        severity="info",
                        page=filename,
                        issue=f"Source ref not found in raw/: {src_ref}",
                        suggestion="Add the source file or update the reference",
                    ))

        for filename in all_filenames:
            has_inbound = any(
                filename.replace(".md", "") in re.findall(r"\[\[([^\]|]+)", p.body)
                for p in self._pages.values()
                if p.filename != filename
            )
            if not has_inbound and len(self._pages) > 1:
                report.orphan_pages.append(filename)
                report.issues.append(LintIssue(
                    severity="info",
                    page=filename,
                    issue="Orphan page: no inbound wikilinks",
                    suggestion="Add wikilinks from related pages",
                ))

        seen_titles: dict[str, str] = {}
        for filename, page in self._pages.items():
            title_key = page.title.lower().strip()
            if title_key in seen_titles:
                report.issues.append(LintIssue(
                    severity="error",
                    page=filename,
                    issue=f"Duplicate concept: '{page.title}' also in {seen_titles[title_key]}",
                    suggestion="Merge the pages or differentiate the titles",
                ))
            else:
                seen_titles[title_key] = filename

        return report

    def get_pages_for_query(self, query: str, max_tokens: int = 50_000) -> list[WikiPage]:
        if self.total_tokens <= max_tokens:
            return list(self._pages.values())

        scored = self.search_pages(query, limit=100)
        selected: list[WikiPage] = []
        used_tokens = 0

        for page, _score in scored:
            if used_tokens + page.token_count > max_tokens:
                break
            selected.append(page)
            used_tokens += page.token_count

        return selected

    def build_context_for_llm(self, query: str, max_tokens: int = 50_000) -> str:
        pages = self.get_pages_for_query(query, max_tokens)
        if not pages:
            return ""

        parts = [f"# Wiki Context (query: {query})\n"]
        parts.append(f"## Index\n{self._index.to_markdown()}\n")
        for page in pages:
            parts.append(f"## {page.title} [{page.page_type.value}]\n")
            parts.append(page.summary)
            parts.append(page.body)
            parts.append("")

        return "\n".join(parts)

    def _load_schema(self) -> None:
        if self.schema_path.exists():
            try:
                text = self.schema_path.read_text(encoding="utf-8")
                self._schema = WikiSchema(
                    name="src.yanzhiti.agents.xingzierai_port Wiki",
                    description=text[:500],
                    conventions=_DEFAULT_SCHEMA.conventions,
                    ingest_rules=_DEFAULT_SCHEMA.ingest_rules,
                    lint_rules=_DEFAULT_SCHEMA.lint_rules,
                )
            except Exception:
                self._schema = _DEFAULT_SCHEMA
        else:
            self._schema = _DEFAULT_SCHEMA

    def _save_schema(self) -> None:
        lines = [
            f"# {self._schema.name}\n",
            f"{self._schema.description}\n",
            "## Conventions\n",
        ]
        for c in self._schema.conventions:
            lines.append(f"- {c}")
        lines.append("\n## Ingest Rules\n")
        for r in self._schema.ingest_rules:
            lines.append(f"- {r}")
        lines.append("\n## Lint Rules\n")
        for r in self._schema.lint_rules:
            lines.append(f"- {r}")
        self.schema_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _load_index(self) -> None:
        if self.index_path.exists():
            text = self.index_path.read_text(encoding="utf-8")
            self._index = WikiIndex.from_markdown(text)
        else:
            self._index = WikiIndex()

    def _save_index(self) -> None:
        self.index_path.write_text(self._index.to_markdown(), encoding="utf-8")

    def _update_index_for_page(self, page: WikiPage) -> None:
        desc = page.summary[:80] if page.summary else page.title
        self._index.entries[page.filename] = desc

    def _load_log(self) -> None:
        self._log = WikiLog()
        if not self.log_path.exists():
            return
        try:
            text = self.log_path.read_text(encoding="utf-8")
            current_entry: Optional[WikiLogEntry] = None
            for line in text.split("\n"):
                m = re.match(r"^##\s+(\d{4}-\d{2}-\d{2})\s*[鈥斺€?]\s*(.+)", line.strip())
                if m:
                    if current_entry:
                        self._log.entries.append(current_entry)
                    current_entry = WikiLogEntry(date=m.group(1), source=m.group(2).strip())
                elif line.strip().startswith("- ") and current_entry:
                    current_entry.changes.append(line.strip()[2:])
            if current_entry:
                self._log.entries.append(current_entry)
        except Exception as e:
            logger.warning(f"Failed to parse wiki log: {e}")

    def _save_log(self) -> None:
        self.log_path.write_text(self._log.to_markdown(), encoding="utf-8")

    def _load_pages(self) -> None:
        self._pages.clear()
        if not self.pages_dir.exists():
            return

        for md_file in self.pages_dir.rglob("*.md"):
            try:
                text = md_file.read_text(encoding="utf-8")
                rel = md_file.relative_to(self.pages_dir)
                filename = rel.name
                page = WikiPage.from_markdown(filename, text)
                self._pages[filename] = page
            except Exception as e:
                logger.warning(f"Failed to load wiki page {md_file}: {e}")

    def _save_page_file(self, page: WikiPage) -> None:
        type_dir = self.pages_dir / page.page_type.value
        type_dir.mkdir(parents=True, exist_ok=True)
        (type_dir / page.filename).write_text(page.to_markdown(), encoding="utf-8")

        flat_path = self.pages_dir / page.filename
        if flat_path.exists():
            flat_path.unlink()

    def _update_backlinks(self, page: WikiPage) -> None:
        wikilinks = re.findall(r"\[\[([^\]|]+)", page.body)
        for link in wikilinks:
            link_file = link if link.endswith(".md") else link + ".md"
            target = self._pages.get(link_file)
            if target and page.filename not in target.backlinks:
                target.backlinks.append(page.filename)
                self._save_page_file(target)

    def _remove_backlinks_to(self, filename: str) -> None:
        page_name = filename.replace(".md", "")
        for page in self._pages.values():
            if page_name in page.backlinks:
                page.backlinks.remove(page_name)
                self._save_page_file(page)
            page.body = page.body.replace(f"[[{page_name}]]", f"~~{page_name}~~")
