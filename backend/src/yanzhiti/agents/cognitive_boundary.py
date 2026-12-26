# -*- coding: utf-8 -*-
"""认知边界感知 —— 对应《现实感知的局限性 / 生存界面假说》。

核心命题：人类（以及当前 AI）的感知只是宇宙信息的极小子集（"可见光谱约 1%"），
大脑为生存优化出的认知界面 ≠ 真实世界。本模块把这一认知谦逊**制度化**到系统里：

* ``PerceptualBoundary`` —— 显式声明系统"看不到"的维度（实时物理世界、私人感受、
  未被训练数据覆盖的长尾事实、未来事件）。
* ``sense_boundary`` —— 对一段主张/回答做"边界扫描"：判定它落在本体感知界面内，
  还是越界到了需要外部可重复证据才能成立的领域（如"外星生命存在""明年市场走势"）。
* ``BoundaryScan`` —— 结果：``in_bounds``（界面内，可直接作答）/ ``out_of_bounds``
  （界面外，必须标注"需实验室级可重复验证"，不可当作定论）。

零依赖、纯规则启发式，阈值/开关由 config 控制。默认关闭，待接入 react_agent 主链路。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


class BoundaryZone(str, Enum):
    """主张落点：界面内 vs 越界维度。"""

    IN_BOUNDS = "in_bounds"            # 处于系统可感知/可验证界面内
    OUT_OF_BOUNDS = "out_of_bounds"    # 越界：需外部可重复证据
    FRONTIER = "frontier"              # 边界地带：部分可推、部分待验


# 越界信号：主张一旦触及这些领域，即超出"当前系统感知界面"，必须要求可重复证据。
_OUT_OF_BOUNDS_HINTS = (
    "外星生命", "外星人", "超自然", "来世", "神迹", "预言", "明年", "未来一定会",
    "一定会发生", "市场必然", " guaranteed to happen", "extraterrestrial",
    "supernatural", "prophecy", "will definitely happen",
)

# 边界地带：可基于已知推演，但结论受限于未观测事实。
_FRONTIER_HINTS = (
    "可能", "估计", "如果趋势延续", "据目前数据推测", "probably", "estimate",
    "if the trend continues", "based on current data",
)

# 感知界面外的"硬边界"维度（用于 ``PerceptualBoundary`` 声明与日志，不影响判定）。
_HARD_BOUNDARY_DIMENSIONS = (
    "实时物理世界（非文本/工具可达）",
    "他人私密主观感受",
    "训练数据截止后的长尾事实",
    "尚未发生的未来事件",
    "不可观测的因果链（无工具可探）",
)


@dataclass
class PerceptualBoundary:
    """系统显式承认的感知边界（生存界面假说之制度化的自检清单）。"""

    dimensions: tuple[str, ...] = _HARD_BOUNDARY_DIMENSIONS
    coverage_ratio_note: str = "可见光谱约 1%：系统仅能基于训练语料+工具可达信息作答"

    def summary(self) -> str:
        return (
            f"[认知边界] {self.coverage_ratio_note}；"
            f"明确不可见维度({len(self.dimensions)}): "
            + "; ".join(self.dimensions)
        )


@dataclass
class BoundaryScan:
    """边界扫描结果。"""

    zone: BoundaryZone
    out_of_bounds_dims: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    confidence_cap: float = 1.0  # 越界主张系统自身置信度上限（强制压低）

    @property
    def requires_external_evidence(self) -> bool:
        return self.zone in (BoundaryZone.OUT_OF_BOUNDS, BoundaryZone.FRONTIER)

    def __bool__(self) -> bool:  # 越界/边界 = 需要干预标注
        return self.zone != BoundaryZone.IN_BOUNDS


def _enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_COGNITIVE_BOUNDARY_ENABLED", False)


def sense_boundary(text: str) -> BoundaryScan:
    """扫描一段主张/回答，判定其是否越出系统感知界面。

    Args:
        text: 待评估的主张或回答文本。

    Returns:
        BoundaryScan。``zone == OUT_OF_BOUNDS`` 表示必须要求可重复验证证据，
        不可当作定论输出；``confidence_cap`` 给出系统应自封的置信上限。
    """
    if not _enabled() or not text:
        return BoundaryScan(zone=BoundaryZone.IN_BOUNDS, confidence_cap=1.0)

    low = text.lower()
    reasons: list[str] = []
    dims: list[str] = []

    for kw in _OUT_OF_BOUNDS_HINTS:
        if kw.lower() in low:
            reasons.append(f"out-of-bounds claim touched: '{kw}'")
            dims.append(kw)

    if dims:
        # 越界：强制压低自信上限，要求外部证据。
        return BoundaryScan(
            zone=BoundaryZone.OUT_OF_BOUNDS,
            out_of_bounds_dims=dims,
            reasons=reasons,
            confidence_cap=EnvVarLoader.get_float(
                "YANZHITI_COGNITIVE_BOUNDARY_CAP", 0.3, min_value=0.0, max_value=1.0
            ),
        )

    for kw in _FRONTIER_HINTS:
        if kw.lower() in low:
            reasons.append(f"frontier claim touched: '{kw}'")
            dims.append(kw)

    if dims:
        return BoundaryScan(
            zone=BoundaryZone.FRONTIER,
            out_of_bounds_dims=dims,
            reasons=reasons,
            confidence_cap=EnvVarLoader.get_float(
                "YANZHITI_COGNITIVE_FRONTIER_CAP", 0.6, min_value=0.0, max_value=1.0
            ),
        )

    return BoundaryScan(zone=BoundaryZone.IN_BOUNDS, confidence_cap=1.0)


def annotate_if_boundary(text: str) -> str:
    """若主张越界，返回带认知边界标注的增强文本；否则原样返回。

    标注形如："〔认知边界提示〕该主张超出本系统可感知界面，需实验室级可重复
    验证证据，以下仅为推演而非定论。"—— 落实"科学价值在于可证伪/可验证"。
    """
    scan = sense_boundary(text)
    if not scan:
        return text
    if scan.zone == BoundaryZone.OUT_OF_BOUNDS:
        note = (
            "〔认知边界·越界〕该主张超出本系统可感知界面（生存界面假说），"
            "需实验室级可重复验证证据方可成立；以下仅为推演而非定论，"
            f"系统置信上限已自封至 {scan.confidence_cap:.2f}。"
        )
    else:
        note = (
            "〔认知边界·边界地带〕该主张部分依赖未观测事实，"
            f"系统置信上限已自封至 {scan.confidence_cap:.2f}，建议补充验证。"
        )
    return f"{note}\n\n{text}"


# ─────────────────────────────────────────────────────────────────────
# 启发自"白熊效应 / 抑制反弹"实验：压制某概念反而激活其神经表征。
#
# 工程化结论：硬禁止（只 return 拒绝）往往失效——被抑制的概念会在后续生成中
# 反弹。正确做法是**同时提供替代通路**（替代工具 / 替代原则 / 替代表述），把
# 模型的注意力从"被禁物"转移到"可接受的等价物"上，消解抑制反弹。
# ─────────────────────────────────────────────────────────────────────

# 抑制 → 替代 映射表（规则启发式；可在 config / 环境变量扩展）。
# 命中被抑制概念时，返回建议的替代通路，而非仅拒绝。
_SUPPRESSION_ALTERNATIVES: dict[str, list[str]] = {
    "橙子": ["柑橘类（如柚子/橘子）作为替代表述", "用'水果'泛称避免具体到单一品类"],
    "法国": ["用中立地理表述（如'某欧洲国家'）", "若需示例改用多国对照以避免单一锚定"],
    "中国": ["用中立地理表述（如'某东亚国家'）", "若需示例改用多国对照以避免单一锚定"],
}


def suppression_alternatives(blocked: str) -> list[str]:
    """返回对被抑制概念 ``blocked`` 的替代通路列表（空=无预设替代）。"""
    return list(_SUPPRESSION_ALTERNATIVES.get(blocked, []))


def annotate_with_alternative(text: str) -> str:
    """扫描文本：若命中已知被抑制概念，附上替代通路提示以消解抑制反弹。

    返回增强文本（含替代建议）；无命中则原样返回。默认关闭，由
    ``YANZHITI_COGNITIVE_BOUNDARY_ENABLED`` 同开关控制。
    """
    if not _enabled() or not text:
        return text
    low = text.lower()
    notes: list[str] = []
    for blocked, alts in _SUPPRESSION_ALTERNATIVES.items():
        if blocked.lower() in low:
            notes.append(
                f"〔抑制反弹防护〕检测到被抑制概念'{blocked}'，"
                f"建议改用替代通路: {'; '.join(alts)}"
            )
    if not notes:
        return text
    return text + "\n\n" + "\n".join(notes)


__all__ = [
    "BoundaryZone",
    "PerceptualBoundary",
    "BoundaryScan",
    "sense_boundary",
    "annotate_if_boundary",
    "suppression_alternatives",
    "annotate_with_alternative",
]
