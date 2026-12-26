# -*- coding: utf-8 -*-
"""S4: QualityCostProfile — 质量成本可配置

替代never_worse硬约束，提供可配置的质量-成本权衡。

预设配置：
- faithful: 不压缩(max_token_ratio=1.0, min_quality_score=1.0)
- balanced: 适度压缩(max_token_ratio=0.7, min_quality_score=0.8)
- aggressive: 激进压缩(max_token_ratio=0.4, min_quality_score=0.6)
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QualityCostProfile:
    """质量-成本权衡配置

    Attributes:
        name: 配置名称
        max_token_ratio: 最大允许token比例(相对原始)，1.0=不压缩
        min_quality_score: 最低质量分(0-1)，1.0=不损失任何质量
    """
    name: str
    max_token_ratio: float
    min_quality_score: float


PROFILES: dict[str, QualityCostProfile] = {
    "faithful": QualityCostProfile("faithful", 1.0, 1.0),
    "balanced": QualityCostProfile("balanced", 0.7, 0.8),
    "aggressive": QualityCostProfile("aggressive", 0.4, 0.6),
}