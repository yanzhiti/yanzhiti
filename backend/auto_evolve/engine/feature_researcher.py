# -*- coding: utf-8 -*-
"""外部输入 → 自进化实施 hint 的研究器。

把用户提供的「一篇文字 / 一个网址（公众号文章、GitHub 仓库、任意网页）」
抓成可读文本，再用现有 RSI LLM（复用 llm_rsi 的熔断/退避/兜底）提炼成
自进化引擎可消费的 hint，交给 AgentSourceEvolutionExecutor 立即落地。

刻意极小化：不新建 LLM 客户端、不调用真实浏览器，全部复用既有能力。
"""
from __future__ import annotations

import os
import re
import urllib.request
from typing import Any

from .llm_rsi import _extract_json

#: 抓取超时（秒）
_FETCH_TIMEOUT = 15
#: 单次抓取正文上限（字节），防止极端大页面撑爆
_FETCH_MAX_BYTES = 300_000
#: 伪装 UA，规避公众号等站点的简单反爬
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def _is_url(s: str) -> bool:
    return re.match(r"^https?://[^\s]+$", s.strip()) is not None


def _fetch_raw(url: str, max_bytes: int = _FETCH_MAX_BYTES) -> str:
    """HTTP(S) GET，带 UA、超时、大小上限。非 200 抛异常。"""
    req = urllib.request.Request(
        url, headers={"User-Agent": _UA, "Accept": "text/html,text/markdown,*/*"}
    )
    with urllib.request.urlopen(req, timeout=_FETCH_TIMEOUT) as resp:  # noqa: S310 SSRF 由调用方白名单协议
        raw = resp.read(max_bytes + 1)
    data = raw.decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
    return data


def _html_to_text(html: str) -> str:
    """极简 HTML→文本：去 script/style，去标签与空行。不依赖 bs4，省依赖。"""
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?is)<br\s*/?>", "\n", html)
    html = re.sub(r"(?is)<li[^>]*>", "\n- ", html)
    text = re.sub(r"(?is)<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"[ \t]+", " ", text)
    # 折叠连续空行
    lines = [l.strip() for l in text.splitlines()]
    out = [l for l in lines if l]
    return "\n".join(out)


def fetch_url(url: str) -> tuple[str, str]:
    """把任意 URL 抓成可读文本。返回 (text, source)。

    GitHub 仓库 → 拉 README（raw.githubusercontent）。其余 → 网页转文本。
    """
    url = url.strip()
    m = re.match(r"^https?://(?:www\.)?github\.com/([^/\s]+)/([^/\s#?]+)", url)
    if m:
        owner, repo = m.group(1), m.group(2)
        for ref in ("HEAD", "main", "master"):
            try:
                raw = _fetch_raw(
                    f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/README.md",
                    max_bytes=_FETCH_MAX_BYTES,
                )
                if raw.strip():
                    return raw[: _FETCH_MAX_BYTES], f"github:{owner}/{repo}"
            except Exception:
                continue
    html = _fetch_raw(url)
    text = _html_to_text(html)
    if not text.strip():
        text = html  # 无法转纯文本时退回原始内容（可能是 markdown/API）
    return text[: _FETCH_MAX_BYTES], "url"


def research(input_str: str, llm: Any) -> dict[str, Any]:
    """用户输入（文字或 URL）→ {source, summary, hint, targets}。

    `llm` 需实现 `.chat(messages, temperature=, max_tokens=) -> str`，
    传入 loop._adapter（复用其主/备熔断、指数退避与兜底）。
    """
    src, content = "text", input_str.strip()
    if _is_url(input_str):
        try:
            content, src = fetch_url(input_str)
        except Exception as exc:
            content = input_str
            src = f"url:fetch-failed:{exc}"

    system = (
        "你是 YANZHITI 自进化系统的研究规划器。下面是用户给出的「外部输入」"
        "（可能是网址抓取的文本，或一段描述/开源项目说明）。请提炼成自进化引擎"
        "可实施的 hint：明确要实现/增强的能力、大致落到哪类源码。\n"
        "只输出一个 JSON（不写任何说明/分析/markdown 围栏，第一行即 JSON，尽量精简）：\n"
        '{"summary":"一句话小结(≤60字)","hint":"给自进化引擎的改进方向(中文,50~200字,'
        '含具体要做的能力),可被 agent 直接用于读源码并落地","targets":[' 
        '"auto_evolve/engine/较小的可改文件名(选填,未知就空数组)" ]}'
    )
    user = f"用户输入：\n{input_str}\n\n抓取到的内容：\n{content[:12000]}"
    try:
        reply = llm.chat(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0.2, max_tokens=8000,
        )
    except Exception as exc:
        reply = ""

    obj = _extract_json(reply) if reply else None
    if isinstance(obj, dict):
        hint = str(obj.get("hint") or obj.get("summary") or input_str)[:500]
        return {
            "source": src,
            "summary": str(obj.get("summary") or "")[:120],
            "hint": hint,
            "targets": obj.get("targets") or [],
            "raw": content[:2000],
        }
    # 降级：直接以原文（或抓取摘要）为 hint
    return {
        "source": src,
        "summary": "",
        "hint": (content[:500] if src != "text" else input_str)[:500],
        "targets": [],
        "raw": content[:2000],
    }