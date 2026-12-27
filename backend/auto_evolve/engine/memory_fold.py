# -*- coding: utf-8 -*-
"""记忆语义折叠：语义等价回测（SPEC-S4-M1）。

压缩/折叠前后必须验证关键实体与约束不丢，不过则不落盘。
折叠采用确定性去重（不生成式改写），确保回测可判定。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class FoldResult:
    accepted: bool
    lost: list[str] = field(default_factory=list)
    folded: list[str] = field(default_factory=list)


def semantic_fold(
    memory: list[str], key_entities: list[str], constraints: list[str]
) -> FoldResult:
    """折叠记忆并做语义等价回测。

    关键实体/约束必须仍能在折叠后的文本中被找到；任一丢失则 accepted=False。
    """
    texts = [str(m) for m in (memory or [])]
    seen: set[str] = set()
    folded: list[str] = []
    for t in texts:
        s = t.strip()
        if s and s not in seen:
            seen.add(s)
            folded.append(s)
    folded_joined = "\n".join(folded)
    lost: list[str] = []
    for ent in (key_entities or []):
        if str(ent) not in folded_joined:
            lost.append(str(ent))
    for con in (constraints or []):
        if str(con) not in folded_joined:
            lost.append(str(con))
    return FoldResult(accepted=not lost, lost=lost, folded=folded)
