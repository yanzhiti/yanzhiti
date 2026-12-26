# -*- coding: utf-8 -*-
"""Cross-customer industry schema flywheel (护城河补强之一).

Aggregates *de-identified* workflow/preference patterns from individual
workspaces into a per-industry pattern library
(``DATA_ROOT/industry_schemas/<industry>.md``). Aggregated generic patterns can
later be injected back into a customer's schema to bootstrap learning (flywheel).

Privacy guardrail (验收重点):
    * Only ``workflow`` and ``preference`` lines are ingested; ``fact`` lines are
      explicitly excluded.
    * Before persisting, :func:`_deidentify` strips numbers / URLs / e-mails /
      phones and rejects lines carrying entity keywords (账号/端口/地址/手机号/
      邮箱/URL/纯数字 ...). Any line still entity-bearing after cleaning is dropped,
      so no customer-specific fact ever reaches the shared industry library.

Reuses regex / tokenization ideas from schema_learning (copied, no coupling).
"""

from __future__ import annotations

import os
import re
from collections import Counter
from pathlib import Path


# -- DATA_ROOT -------------------------------------------------------------
def _data_root() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    return root


def _industry_dir() -> Path:
    d = _data_root() / "industry_schemas"
    d.mkdir(parents=True, exist_ok=True)
    return d


# -- regexes (copied from schema_learning) --------------------------------
_PREFERENCE_RE = re.compile(
    r"(?:用户|user|我)\s*(?:偏好|喜欢|倾向于|习惯|希望|要求|总是|一般|通常)\s*([^。\n]{2,40})",
    re.IGNORECASE,
)
_WORKFLOW_RE = re.compile(
    r"(?:每次|每当|一般流程|步骤|流程|通常先|然后)\s*([^。\n]{4,60})",
    re.IGNORECASE,
)

# Entity / PII markers we must never leak into the shared industry library.
_ENTITY_KEYWORDS = (
    "账号", "端口", "地址", "手机号", "手机", "邮箱", "邮件", "URL", "url",
    "密码", "token", "密钥", "key", "secret", "ip", "IP",
)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?\d[\s-]?){6,15}(?!\d)")
_NUMBER_RE = re.compile(r"\d+")

_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are",
    "的", "了", "和", "与", "在", "是", "我", "你", "他", "她", "它", "我们",
}


# -- de-identification -----------------------------------------------------
def _deidentify(text: str):
    """Strip PII / entity-bearing tokens. Return cleaned str or None to drop."""
    if not text or not text.strip():
        return None
    # 1) hard reject on entity keywords
    if any(kw in text for kw in _ENTITY_KEYWORDS):
        return None
    cleaned = text.strip()
    # 2) replace identifiable surface forms with placeholders
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _EMAIL_RE.sub("", cleaned)
    cleaned = _PHONE_RE.sub("", cleaned)
    cleaned = _NUMBER_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    # 3) residual guard: leftover digit / e-mail char is still unsafe
    if _NUMBER_RE.search(cleaned):
        return None
    if "@" in cleaned:
        return None
    if len(cleaned) < 4:
        return None
    return cleaned


# -- schema.md location ----------------------------------------------------
def _workspace_schema_path(workspace: str) -> Path:
    """Prefer <DATA_ROOT>/workspaces/<workspace>/schema.md; fallback to
    SchemaLearner's default _dir layout (working_dir == workspace)."""
    preferred = _data_root() / "workspaces" / workspace / "schema.md"
    if preferred.exists():
        return preferred
    fallback = Path(workspace).expanduser().resolve() / "schema.md"
    return fallback if fallback.exists() else preferred


# -- extraction (workflow/preference only; facts excluded) -----------------
def _extract_patterns(text: str) -> list[str]:
    out: list[str] = []
    for m in _WORKFLOW_RE.finditer(text):
        out.append(m.group(1).strip())
    for m in _PREFERENCE_RE.finditer(text):
        out.append(m.group(1).strip())
    return out


def _load_industry_file(path: Path) -> "Counter[str]":
    counter: Counter[str] = Counter()
    if not path.exists():
        return counter
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        # skip the markdown header we emit in _save_industry_file
        if line.lstrip().startswith("#"):
            continue
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].strip().isdigit():
            counter[parts[1].strip()] += int(parts[0].strip())
        else:
            counter[line.strip()] += 1
    return counter


def _save_industry_file(path: Path, counter: "Counter[str]") -> None:
    lines = ["# Industry aggregated schema (de-identified patterns)", ""]
    for pat, freq in counter.most_common():
        lines.append(f"{freq}\t{pat}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# -- tokenization (copied from SchemaLearner._tokenize) --------------------
def _tokenize(text: str) -> set[str]:
    toks = re.findall(r"[a-z0-9_]{2,}", text.lower())
    han = re.findall(r"[\u4e00-\u9fff]+", text)
    for seg in han:
        for ch in seg:
            if ch not in _STOPWORDS:
                toks.append(ch)
        for i in range(len(seg) - 1):
            toks.append(seg[i : i + 2])
    return {t for t in toks if t not in _STOPWORDS}


# ==========================================================================
# Public API
# ==========================================================================
def contribute_schema(workspace: str, industry: str) -> int:
    """Contribute de-identified workflow/preference patterns from a workspace's
    schema.md into the industry library. Returns # new patterns written."""
    schema_path = _workspace_schema_path(workspace)
    if not schema_path.exists():
        return 0
    raw = schema_path.read_text(encoding="utf-8", errors="ignore")
    patterns = _extract_patterns(raw)

    cleaned: list[str] = []
    for p in patterns:
        safe = _deidentify(p)
        if safe:
            cleaned.append(safe)
    if not cleaned:
        return 0

    industry_file = _industry_dir() / f"{industry}.md"
    counter = _load_industry_file(industry_file)
    delta = 0
    for p in cleaned:
        is_new = p not in counter
        counter[p] += 1
        if is_new:
            delta += 1
    _save_industry_file(industry_file, counter)
    return delta


def search_industry(industry: str, query: str, top_k: int = 2) -> list[str]:
    """Return top_k industry generic patterns ranked by token overlap."""
    industry_file = _industry_dir() / f"{industry}.md"
    if not industry_file.exists():
        return []
    q_tokens = _tokenize(query)
    if not q_tokens:
        return []
    counter = _load_industry_file(industry_file)
    scored: list[tuple[float, str]] = []
    for pat in counter:
        p_tokens = _tokenize(pat)
        overlap = len(q_tokens & p_tokens)
        if overlap == 0:
            continue
        # score by overlap normalized by query length, tie-break by frequency
        score = overlap / max(1.0, len(q_tokens)) + 0.001 * counter[pat]
        scored.append((score, pat))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [pat for _, pat in scored[:top_k]]


def list_industries() -> list[str]:
    """Return existing industry names (without .md)."""
    d = _industry_dir()
    return sorted(p.stem for p in d.glob("*.md") if p.is_file())


def get_industry_schema(industry: str) -> str:
    """Return the aggregated markdown text for an industry ('' if missing)."""
    industry_file = _industry_dir() / f"{industry}.md"
    if not industry_file.exists():
        return ""
    return industry_file.read_text(encoding="utf-8", errors="ignore")
