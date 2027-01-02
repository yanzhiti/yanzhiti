# -*- coding: utf-8 -*-
"""五级可验证奖励（SPEC-S5-M1）。

FORMAL / BEHAVIORAL / STATISTICAL / HUMAN / ADVERSARIAL 五级。
低级别失败会阻断高级别采纳——FORMAL 都没过就不看行为/统计证据。
对应文章「验证器要验准」：把 LLM 自评降级为其中一路信号，
优先用形式化/行为/统计等可机器核验的证据。
"""
from __future__ import annotations

import ast
from dataclasses import dataclass
from enum import Enum
from typing import Any


class RewardLevel(str, Enum):
    FORMAL = "FORMAL"
    BEHAVIORAL = "BEHAVIORAL"
    STATISTICAL = "STATISTICAL"
    HUMAN = "HUMAN"
    ADVERSARIAL = "ADVERSARIAL"


# 由低到高的阻断顺序
_LEVEL_ORDER = (
    RewardLevel.FORMAL,
    RewardLevel.BEHAVIORAL,
    RewardLevel.STATISTICAL,
    RewardLevel.HUMAN,
    RewardLevel.ADVERSARIAL,
)


@dataclass
class RewardSignal:
    level: RewardLevel
    verified: bool
    reason: str = ""


class VerifiableReward:
    """可验证奖励评估器。

    只对 enabled 中的级别做核验；按 _LEVEL_ORDER 从低到高，
    遇到第一个失败级别立即返回该级别 verified=False（阻断链）。
    """

    def __init__(self, enabled: Any = None) -> None:
        self.enabled = set(enabled or ())

    def evaluate(self, candidate: dict[str, Any]) -> RewardSignal:
        if not isinstance(candidate, dict):
            candidate = {}
        if not self.enabled:
            return RewardSignal(level=RewardLevel.FORMAL, verified=False, reason="no_enabled_levels")
        for level in _LEVEL_ORDER:
            if level not in self.enabled:
                continue
            ok, reason = self._verify_level(level, candidate)
            if not ok:
                return RewardSignal(level=level, verified=False, reason=reason)
        # 所有启用级别都通过 → 取已启用中的最高级作为信号级别
        passed = [lv for lv in _LEVEL_ORDER if lv in self.enabled]
        top = passed[-1] if passed else RewardLevel.FORMAL
        return RewardSignal(level=top, verified=True, reason="all_enabled_levels_passed")

    @staticmethod
    def _verify_level(level: RewardLevel, candidate: dict[str, Any]) -> tuple[bool, str]:
        if level == RewardLevel.FORMAL:
            code = candidate.get("code")
            if not isinstance(code, str) or not code.strip():
                return False, "no_code"
            try:
                ast.parse(code)
                return True, "ast_parse_ok"
            except SyntaxError as exc:
                return False, f"syntax_error: {exc.msg}"
        if level == RewardLevel.BEHAVIORAL:
            return bool(candidate.get("behavior_ok")), "behavior_ok_flag"
        if level == RewardLevel.STATISTICAL:
            return bool(candidate.get("statistical_ok")), "statistical_ok_flag"
        if level == RewardLevel.HUMAN:
            return bool(candidate.get("human_ok")), "human_ok_flag"
        if level == RewardLevel.ADVERSARIAL:
            return bool(candidate.get("adversarial_ok")), "adversarial_ok_flag"
        return False, "unknown_level"