# -*- coding: utf-8 -*-
"""AEGIS 自进化闭环驱动 —— 借鉴 XINGZIERAI51 evolution/aegis.py 设计。

YanZhiTi 已有 ``skill_system/evolution.py``（被动式 versioned SKILL.md +
rollback），但缺少"**自动驱动闭环**"：什么时候从经验蒸馏、用什么门禁放行、
被拒如何写回、低频原则如何剪枝。本模块在现有 evolution 之上提供节奏驱动：

    distill（从运行经验蒸馏候选改进）
      → eval_gate（红队对抗 + 证伪门禁，双重合取，任意不通过即打回）
      → apply（通过则 evolve() 落盘）
      → 被拒写回（记录 valence surprise，后续降低同类尝试）
      → prune（低分且样本足够 → 弃用/剪枝）

证伪门禁（对应《科学精神本质：证伪优先》）：一个进化提案若其结论不可证伪
（缺可检验推论），视为科学价值偏低，不予放行。自进化因此只吸收"可被推翻/可被
验证"的经验，而非把过度自信的结论固化进技能。门禁默认开启，由
``YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED`` 控制。

默认全部关闭，由 config.auto_evolve.enabled 显式开启。蒸馏函数由调用方注入
（因为"经验"来源依赖具体 runtime），本模块只负责闭环编排与门禁。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from ...constant import EnvVarLoader
from ..red_team import RedTeamCritic, RedTeamVerdict
from ..falsification import assess_falsifiability
from .signal_detector import SignalDetector

logger = logging.getLogger(__name__)


@dataclass
class EvolveProposal:
    skill_dir: str
    new_content: str
    note: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass
class EvolveOutcome:
    applied: bool
    accepted: bool
    rejected: bool
    reason: str = ""
    version: Optional[int] = None


# 默认门禁阈值：红队脆弱度超过此值 → 打回。
_REDTEAM_REJECT_ABOVE = 0.6


class AegisLoop:
    """自进化闭环驱动。

    闭环： distill → eval_gate（红队 + 证伪双重门禁）→ apply → 被拒写回 → prune。

    证伪门禁（新增）：对应《科学精神本质：证伪优先》——一个进化提案若其结论
    不可证伪（缺可检验推论），则视为科学价值偏低，不予放行。这强制自进化只吸收
    "可被推翻/可被验证"的经验，而非把过度自信的结论固化进技能。

    Args:
        distiller: ``() -> list[EvolveProposal]`` 从经验产出候选改进。
        red_team: 可选 RedTeamCritic，用于 eval_gate。
        on_reject: 可选回调 ``(proposal, result) -> None``，记录被拒写回。
        min_confidence: eval_gate 最低置信（若 proposal 带 confidence）。
        falsification_gate: 是否开启证伪门禁（默认跟随
            ``YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED``，未设则 True）。
        min_falsifiability: 放行的可证伪度下限 [0,1]。
    """

    def __init__(
        self,
        distiller: Optional[Callable[[], list[EvolveProposal]]] = None,
        red_team: Optional[RedTeamCritic] = None,
        on_reject: Optional[Callable[[EvolveProposal, "EvolveOutcome"], None]] = None,
        min_confidence: float = 0.5,
        falsification_gate: Optional[bool] = None,
        min_falsifiability: Optional[float] = None,
        rewarder: Optional["GradedReward"] = None,
    ) -> None:
        self._distiller = distiller
        self._red_team = red_team or RedTeamCritic(threshold=_REDTEAM_REJECT_ABOVE)
        self._on_reject = on_reject
        # 结果导向定量打分器（原则 #4）：用业务 KPI reward 调制门禁阈值。
        # 高 reward 提案降低红队脆弱度阈值（更易放行），低 reward 提高（更严）。
        self._rewarder = rewarder
        self._min_confidence = min_confidence
        self._falsification_gate = (
            EnvVarLoader.get_bool("YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED", True)
            if falsification_gate is None
            else falsification_gate
        )
        self._min_falsifiability = (
            EnvVarLoader.get_float(
                "YANZHITI_AEGIS_FALSIFIABLE_MIN", 0.5,
                min_value=0.0, max_value=1.0,
            )
            if min_falsifiability is None
            else min_falsifiability
        )
        # 伪进化预筛门禁（移植自 xingzierai-evoplatform SignalDetector）。
        # 在红队/证伪之前做廉价预筛，命中伪进化直接打回，避免浪费后续算力。
        self._signal_detector = SignalDetector()

    def gate(
        self,
        proposal: EvolveProposal,
        existing_skill: Optional[str] = None,
        metrics: Optional[dict] = None,
        threshold_override: Optional[float] = None,
    ) -> RedTeamVerdict:
        """eval_gate：伪进化预筛 + 红队对抗 + 证伪门禁 的三重合取。

        任一门禁不通过即 REJECTED。伪进化预筛默认开启（零依赖启发式）；证伪门禁
        默认开启，由 ``YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED`` 控制。
        ``threshold_override`` 可选，由 GradedReward 调制红队脆弱度阈值（结果导向）。
        """
        target = proposal.new_content or proposal.note

        # 0) 伪进化预筛：循环论证 / 纯措辞刷新 / 新颖度过低 / 噪声等直接打回。
        sig_gate = self._signal_detector.gate(target, existing_skill, metrics)
        if sig_gate.verdict == RedTeamVerdict.REJECTED:
            logger.info(
                "aegis: pseudo-evolution gate blocked %s: %s",
                proposal.skill_dir, "; ".join(sig_gate.findings),
            )
            return RedTeamVerdict.REJECTED

        # 1) 红队对抗（阈值可被 rewarder 调制）
        red_team = self._red_team
        if threshold_override is not None:
            red_team = RedTeamCritic(threshold=threshold_override)
        rt = red_team.attack(target)
        if rt.verdict == RedTeamVerdict.REJECTED:
            return RedTeamVerdict.REJECTED

        # 2) 证伪门禁：提案结论必须可被检验，否则下落为 REJECTED。
        #    对应《科学精神本质：证伪优先》——只吸收可被推翻/验证的经验。
        if self._falsification_gate:
            rep = assess_falsifiability(target)
            if not rep.is_scientific:
                logger.info(
                    "aegis: falsification gate blocked %s (score=%.2f)",
                    proposal.skill_dir, rep.score,
                )
                return RedTeamVerdict.REJECTED

        # 红队 CONDITIONAL（带条件）放行；纯 PASSED 也放行。
        return rt.verdict

    def run_once(self) -> list[EvolveOutcome]:
        """执行一轮闭环。返回每个 proposal 的处理结果。

        红队 REJECTED 或证伪门禁不通过 → 打回并触发 on_reject 写回 valence surprise。
        """
        if self._distiller is None:
            return []
        proposals = self._distiller()
        outcomes: list[EvolveOutcome] = []
        for p in proposals:
            # 结果导向调制：用 rewarder 对提案关联原则的累积 reward 调整红队阈值。
            # reward 高 → 阈值放宽（更易放行）；reward 低/无 → 维持原阈值（更严）。
            threshold_override = None
            if self._rewarder is not None:
                rule_ids = p.metadata.get("rule_ids", []) if p.metadata else []
                avg = self._rewarder.average_reward(rule_ids)
                # avg ∈ [-1,1]；映射到阈值偏移 [-0.15, +0.15]
                threshold_override = _REDTEAM_REJECT_ABOVE - 0.15 * avg
            verdict = self.gate(p, threshold_override=threshold_override)
            if verdict == RedTeamVerdict.REJECTED:
                outcome = EvolveOutcome(
                    applied=False, accepted=False, rejected=True,
                    reason="gate_rejected",
                )
                if self._on_reject:
                    self._on_reject(p, outcome)
                logger.info("aegis: rejected proposal for %s", p.skill_dir)
                outcomes.append(outcome)
                continue
            # 通过门禁 → 落盘（复用现有 evolution.evolve）。
            try:
                from ..skill_system.evolution import evolve

                entry = evolve(
                    p.skill_dir, p.new_content,
                    note=p.note or "aegis auto-evolve",
                    source="experience", metadata=p.metadata,
                )
                outcomes.append(EvolveOutcome(
                    applied=True, accepted=True, rejected=False,
                    version=entry.get("version"),
                ))
                logger.info("aegis: evolved %s -> %s", p.skill_dir, entry.get("label"))
            except Exception as exc:
                logger.warning("aegis: evolve failed for %s: %s", p.skill_dir, exc)
                outcomes.append(EvolveOutcome(
                    applied=False, accepted=False, rejected=False, reason=str(exc)
                ))
        return outcomes

    @staticmethod
    def prune_log(history: list[dict]) -> list[int]:
        """周期性剪枝：返回应弃用的版本号（低频/被拒经验）。

        经验：source != experience 的低版本，或 note 标记为 rejected 的版本
        可标记弃用——被证伪门禁打回的经验不会沉淀进技能库。
        """
        stale: list[int] = []
        for e in history:
            note = str(e.get("note", "")).lower()
            is_rejected = "rejected" in note or e.get("rejected", False)
            if is_rejected or (
                e.get("source") != "experience" and e.get("version", 0) < 2
            ):
                stale.append(e.get("version"))
        return stale


__all__ = ["EvolveProposal", "EvolveOutcome", "AegisLoop"]
