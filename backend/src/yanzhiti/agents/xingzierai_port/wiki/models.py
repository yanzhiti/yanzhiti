# -*- coding: utf-8 -*-

from __future__ import annotations



import re

from datetime import datetime, timezone

from enum import Enum

from typing import Any, Optional



from pydantic import BaseModel, Field





class WikiPageType(str, Enum):

    CONCEPT = "concept"

    ENTITY = "entity"

    SOURCE = "source"

    COMPARISON = "comparison"

    INSIGHT = "insight"

    TIMELINE = "timeline"

    OVERVIEW = "overview"

    META = "meta"





class WikiPage(BaseModel):

    filename: str = Field(..., description="wiki/pages/ 涓嬬殑鏂囦欢鍚? 濡?transformer-architecture.md")

    page_type: WikiPageType = Field(WikiPageType.CONCEPT)

    title: str = Field("")

    summary: str = Field("")

    tags: list[str] = Field(default_factory=list)

    body: str = Field("")

    backlinks: list[str] = Field(default_factory=list, description="寮曠敤姝闈殑鍏朵粬椤甸潰鏂囦欢鍚")

    source_refs: list[str] = Field(default_factory=list, description="Layer 1 raw/ 涓?殑婧愭枃浠跺悕")

    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    token_count: int = Field(0, description="Approximate token count (chars/4)")



    def to_markdown(self) -> str:

        frontmatter = (

            f"---\n"

            f"type: {self.page_type.value}\n"

            f"tags: [{', '.join(self.tags)}]\n"

            f"sources: [{', '.join(self.source_refs)}]\n"

            f"created: {self.created_at}\n"

            f"updated: {self.updated_at}\n"

            f"---\n\n"

        )

        content = f"# {self.title}\n\n{self.summary}\n\n{self.body}\n"

        if self.backlinks:

            content += "\n## Backlinks\n"

            for bl in self.backlinks:

                name = bl.replace(".md", "").replace("-", " ")

                content += f"- [[{bl.replace('.md', '')}|{name}]]\n"

        return frontmatter + content



    @classmethod

    def from_markdown(cls, filename: str, text: str) -> "WikiPage":

        page_type = WikiPageType.CONCEPT

        tags: list[str] = []

        source_refs: list[str] = []

        created_at = ""

        updated_at = ""

        body_start = 0



        fm_match = re.match(r"^---\s*\n(.*)\n---\s*\n", text, re.DOTALL)

        if fm_match:

            body_start = fm_match.end()

            fm_text = fm_match.group(1)

            for line in fm_text.split("\n"):

                line = line.strip()

                if line.startswith("type:"):

                    try:

                        page_type = WikiPageType(line.split(":", 1)[1].strip())

                    except ValueError:

                        pass

                elif line.startswith("tags:"):

                    tag_str = line.split(":", 1)[1].strip().strip("[]")

                    tags = [t.strip() for t in tag_str.split(",") if t.strip()]

                elif line.startswith("sources:"):

                    src_str = line.split(":", 1)[1].strip().strip("[]")

                    source_refs = [s.strip() for s in src_str.split(",") if s.strip()]

                elif line.startswith("created:"):

                    created_at = line.split(":", 1)[1].strip()

                elif line.startswith("updated:"):

                    updated_at = line.split(":", 1)[1].strip()



        body_text = text[body_start:]

        title = ""

        summary = ""

        body = body_text



        title_match = re.match(r"#\s+(.+)\n", body_text)

        if title_match:

            title = title_match.group(1).strip()

            rest = body_text[title_match.end():]

            parts = rest.split("\n\n", 1)

            summary = parts[0].strip() if parts else ""

            body = parts[1].strip() if len(parts) > 1 else ""



        wikilinks = re.findall(r"\[\[([^\]|]+)", body_text)

        backlinks: list[str] = []



        now = datetime.now(timezone.utc).isoformat()

        return cls(

            filename=filename,

            page_type=page_type,

            title=title,

            summary=summary,

            tags=tags,

            body=body,

            backlinks=backlinks,

            source_refs=source_refs,

            created_at=created_at or now,

            updated_at=updated_at or now,

            token_count=max(1, len(body_text) // 4),

        )





class WikiIndex(BaseModel):

    entries: dict[str, str] = Field(default_factory=dict, description="filename -> one-line description")



    def to_markdown(self) -> str:

        lines = ["# Wiki Index\n"]

        for name in sorted(self.entries.keys()):

            lines.append(f"- [[{name.replace('.md', '')}|{name.replace('.md', '')}]]: {self.entries[name]}")

        return "\n".join(lines) + "\n"



    @classmethod

    def from_markdown(cls, text: str) -> "WikiIndex":

        entries: dict[str, str] = {}

        for line in text.split("\n"):

            m = re.match(r"-\s+\[\[([^\]|]+)\|?([^\]]*)\]\]:\s*(.+)", line.strip())

            if m:

                filename = m.group(1).strip()

                if not filename.endswith(".md"):

                    filename += ".md"

                entries[filename] = m.group(3).strip()

        return cls(entries=entries)





class WikiLogEntry(BaseModel):

    date: str = Field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))

    source: str = Field("", description="Source filename from raw/")

    changes: list[str] = Field(default_factory=list)



    def to_markdown(self) -> str:

        lines = [f"## {self.date} 鈥?{self.source}\n"]

        for c in self.changes:

            lines.append(f"- {c}")

        return "\n".join(lines) + "\n"





class WikiLog(BaseModel):

    entries: list[WikiLogEntry] = Field(default_factory=list)



    def to_markdown(self) -> str:

        lines = ["# Wiki Log\n"]

        for entry in self.entries:

            lines.append(entry.to_markdown())

        return "\n".join(lines) + "\n"





class IngestResult(BaseModel):

    source_file: str

    pages_created: list[str] = Field(default_factory=list)

    pages_updated: list[str] = Field(default_factory=list)

    index_updated: bool = False

    log_entry: Optional[WikiLogEntry] = None

    tokens_used: int = 0

    error: Optional[str] = None





class LintIssue(BaseModel):

    severity: str = Field("warning", description="error, warning, info")

    page: str = Field("", description="Affected page filename")

    issue: str = Field("")

    suggestion: str = Field("")





class LintReport(BaseModel):

    total_pages: int = 0

    issues: list[LintIssue] = Field(default_factory=list)

    orphan_pages: list[str] = Field(default_factory=list)

    broken_links: list[dict[str, str]] = Field(default_factory=list, description="[{source, target}]")

    missing_backlinks: list[dict[str, str]] = Field(default_factory=list, description="[{source, target}]")

    coverage_gaps: list[str] = Field(default_factory=list)

    checked_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())



    @property

    def has_errors(self) -> bool:

        return any(i.severity == "error" for i in self.issues)





class QueryResult(BaseModel):

    answer: str = ""

    source_pages: list[str] = Field(default_factory=list)

    source_raw_files: list[str] = Field(default_factory=list)

    confidence: float = Field(1.0, ge=0.0, le=1.0)

    tokens_used: int = 0

    from_cache: bool = Field(False, description="Whether result came from RAG vector cache")





class WikiSchema(BaseModel):

    name: str = Field("src.yanzhiti.agents.xingzierai_port Wiki")

    description: str = Field("")

    conventions: list[str] = Field(default_factory=list)

    page_types: list[WikiPageType] = Field(default_factory=lambda: list(WikiPageType))

    ingest_rules: list[str] = Field(default_factory=list)

    lint_rules: list[str] = Field(default_factory=list)

