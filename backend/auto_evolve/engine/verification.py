# -*- coding: utf-8 -*-
"""验证器 fail-closed 裁决（SPEC-S0-M2）。

文章「验不准」死穴的直接对策：任何验证器在「无法判断 / 异常 / 依赖缺失」
时，必须返回 UNKNOWN（视同拒绝），禁止 return True 兜底。

遵循 engine 的 no_raise 约定：safe_verify 吞掉所有异常并转化为裁决，绝不外抛。
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Callable


class Verdict(str, Enum):
    PASS = "pass"
    DENY = "deny"
    UNKNOWN = "unknown"


def is_adoptable(verdict: Verdict) -> bool:
    """只有明确 PASS 才可采纳；DENY / UNKNOWN 一律拒绝。"""
    return verdict == Verdict.PASS


def safe_verify(fn: Callable[[], Any]) -> Verdict:
    """执行验证函数并把异常转化为 UNKNOWN（fail-closed）。

    - fn() 严格返回 True → PASS
    - fn() 返回其它真值 → UNKNOWN（无法确证，保守拒绝）
    - fn() 返回假值 → DENY
    - fn() 抛任何异常（含 ImportError 依赖缺失）→ UNKNOWN
    """
    if not callable(fn):
        return Verdict.UNKNOWN
    try:
        result = fn()
    except Exception:  # noqa: BLE001 — fail-closed：任何异常都不得当作通过
        return Verdict.UNKNOWN
    if result is True:
        return Verdict.PASS
    if result:
        return Verdict.UNKNOWN
    return Verdict.DENY
