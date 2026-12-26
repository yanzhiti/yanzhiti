# -*- coding: utf-8 -*-
"""YanZhiTi plaza market provider.

Public OpenAPI (no auth required for GET) via hub's shared async client.


"""

from __future__ import annotations

import re
import urllib.parse
from pathlib import Path

import httpx

from ...agents.skill_system.hub import http_json_get
from ...agents.skills.sop_runner import SKILLS_DIR
from ..schema import MarketResult
from .base import MARKET_SEARCH_TIMEOUT_S


_BASE_URL = "https://platform.yanzhiticore.io"
_SEARCH_PATH = "/openapi/v1/skills"
# Upstream hard limit: page_size must be 1..100 (400 otherwise).
_MAX_PAGE_SIZE = 100

# Local, self-hosted skills shipped with the platform. These are listed as
# "yanzhiti-local" source so the market becomes a real ecosystem entry point
# (护城河补强之三) rather than only a remote search proxy.
_LOCAL_SKILL_BILLING_MODE = "per_call"


class YanZhiTiProvider:
    key = "yanzhiti"
    label = "YanZhiTi"
    supports_browse = True

    def available(self) -> tuple[bool, str | None]:
        return True, None

    async def search(
        self,
        query: str,
        limit: int,
        page: int,
        lang: str = "en",
        category: str | None = None,
    ) -> tuple[list[MarketResult], bool, int | None]:
        url = f"{_BASE_URL}{_SEARCH_PATH}"
        page_size = max(1, min(int(limit), _MAX_PAGE_SIZE))
        params: dict[str, str | int] = {
            "page_size": page_size,
            "page_number": max(1, int(page)),
        }
        needle = query.strip()
        if needle:
            params["search"] = needle
        cat = (category or "").strip()
        if cat:
            params["category"] = cat
        try:
            body = await http_json_get(
                url,
                params=params,
                timeout=MARKET_SEARCH_TIMEOUT_S,
            )
        except httpx.HTTPStatusError as e:
            raise RuntimeError(
                f"YanZhiTi search returned HTTP {e.response.status_code}",
            ) from e
        if not isinstance(body, dict) or not body.get("success", True):
            message = (
                body.get("message", "unknown error")
                if isinstance(body, dict)
                else "non-JSON response"
            )
            raise RuntimeError(f"YanZhiTi search failed: {message}")

        data = body.get("data") if isinstance(body, dict) else None
        items: list[dict[str, object]] = []
        upstream_total: int | None = None
        if isinstance(data, dict):
            if isinstance(data.get("skills"), list):
                items = [s for s in data["skills"] if isinstance(s, dict)]
            raw_total = data.get("total")
            if isinstance(raw_total, int) and raw_total >= 0:
                upstream_total = raw_total

        results: list[MarketResult] = []
        for item in items:
            converted = _to_market_result(item, lang)
            if converted is not None:
                results.append(converted)

        total = upstream_total if upstream_total is not None else len(results)

        # Supplement remote results with locally shipped skills (ecosystem entry
        # point). Local skills are appended when query is empty (browse) or the
        # skill name/description matches the query.
        local_results = self.browse_local_skills(query=needle)
        results.extend(local_results)
        total = upstream_total if upstream_total is not None else len(results)
        has_more = page * page_size < total
        return results, has_more, total

    def browse_local_skills(self, query: str = "") -> list[MarketResult]:
        """Scan ``agents/skills/*/SKILL.md`` and expose them as market results.

        Source is ``yanzhiti-local`` and ``billing_mode`` defaults to per_call.
        This turns privately shipped skills into discoverable ecosystem entries.
        """
        results: list[MarketResult] = []
        if not SKILLS_DIR.is_dir():
            return results
        needle = query.strip().lower()
        for skill_dir in sorted(SKILLS_DIR.iterdir()):
            if not skill_dir.is_dir():
                continue
            skill_md = skill_dir / "SKILL.md"
            if not skill_md.exists():
                continue
            meta = _parse_skill_md(skill_md)
            name = meta.get("name") or skill_dir.name
            description = meta.get("description") or ""
            if needle:
                hay = f"{name} {description}".lower()
                if needle not in hay:
                    continue
            slug = skill_dir.name
            results.append(
                MarketResult(
                    source="yanzhiti-local",
                    slug=slug,
                    name=name,
                    description=description or None,
                    source_url=f"local://skills/{slug}",
                    version="local",
                    author="yanzhiti",
                    icon_url=None,
                    stats=None,
                    billing_mode=_LOCAL_SKILL_BILLING_MODE,
                )
            )
        return results


def _parse_skill_md(path: Path) -> dict[str, str]:
    """Extract ``name`` / ``description`` from a SKILL.md front-matter block."""
    text = path.read_text(encoding="utf-8", errors="ignore")
    name = description = ""
    m = re.search(r"^name:\s*(.+)$", text, re.MULTILINE)
    if m:
        name = m.group(1).strip()
    m = re.search(r"^description:\s*(.+)$", text, re.MULTILINE)
    if m:
        description = m.group(1).strip()
    return {"name": name, "description": description}


def _to_market_result(
    item: dict[str, object],
    lang: str,
) -> MarketResult | None:
    skill_id = _str(item.get("id"))
    if not skill_id:
        return None
    display_name = _str(item.get("display_name")) or skill_id
    description = _localized(item, "description", lang) or _opt_str(
        item.get("description"),
    )
    developer = _str(item.get("developer")) or _str(item.get("owner"))
    # Use the stable `id` (@owner/name), not details_url's UUID — the
    # install resolver must parse owner/name back out of source_url.
    quoted_id = urllib.parse.quote(skill_id, safe="@/")
    source_url = f"{_BASE_URL}/skills/{quoted_id}"
    stats: dict[str, str | int] = {}
    downloads = _opt_int(item.get("downloads"))
    if downloads is not None:
        stats["downloads"] = downloads
    views = _opt_int(item.get("view_count"))
    if views is not None:
        stats["views"] = views
    category = _localized(item, "category", lang) or _opt_str(
        item.get("category"),
    )
    if category:
        stats["category"] = category
    return MarketResult(
        source="yanzhiti",
        slug=skill_id,
        name=display_name,
        description=description,
        source_url=source_url,
        version=_opt_str(item.get("version")),
        author=developer or None,
        icon_url=_opt_str(item.get("logo_url")),
        stats=stats or None,
    )


def _localized(
    item: dict[str, object],
    field: str,
    lang: str,
) -> str | None:
    """Pick `locales[lang][field]`, falling back to the other locale."""
    locales = item.get("locales")
    if not isinstance(locales, dict):
        return None
    primary = "zh" if str(lang).lower().startswith("zh") else "en"
    fallback = "en" if primary == "zh" else "zh"
    for code in (primary, fallback):
        entry = locales.get(code)
        if isinstance(entry, dict):
            text = _opt_str(entry.get(field))
            if text:
                return text
    return None


def _str(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    return ""


def _opt_str(value: object) -> str | None:
    s = _str(value)
    return s or None


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


provider = YanZhiTiProvider()
