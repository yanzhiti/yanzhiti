# -*- coding: utf-8 -*-
"""PII masking for imported knowledge entries.

Regex-only v0.1 (SPEC F2): phone numbers, ID cards, emails, WeChat IDs.
Anything matched is replaced by a placeholder so no raw PII ever lands in
a knowledge pack that the LLM will later quote to customers.
"""

from __future__ import annotations

import re
from typing import Tuple

_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)|(?<!\d)\d{15}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_WECHAT_RE = re.compile(
    r"(?:微信|weixin|wx|vx|V信)[号:\s：]*([A-Za-z][A-Za-z0-9_-]{5,19})", re.IGNORECASE
)
_LANDLINE_RE = re.compile(r"(?<!\d)0\d{2,3}-\d{7,8}(?!\d)")

_PLACEHOLDERS = {
    "phone": "[手机号]",
    "id_card": "[证件号]",
    "email": "[邮箱]",
    "wechat": "[微信号]",
    "landline": "[电话]",
}


def mask_pii(text: str) -> Tuple[str, int]:
    """Mask all known PII kinds. Returns (masked_text, hit_count)."""
    hits = 0
    out = _ID_CARD_RE.sub(_PLACEHOLDERS["id_card"], text)
    hits += len(_ID_CARD_RE.findall(text))
    for name, pattern in (
        ("phone", _PHONE_RE),
        ("landline", _LANDLINE_RE),
        ("email", _EMAIL_RE),
        ("wechat", _WECHAT_RE),
    ):
        matches = pattern.findall(text)
        hits += sum(1 if isinstance(m, str) else len(m) for m in matches)
        out = pattern.sub(_PLACEHOLDERS[name], out)
    return out, hits
