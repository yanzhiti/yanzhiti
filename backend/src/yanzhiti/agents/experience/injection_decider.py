# -*- coding: utf-8 -*-
"""InjectionDecider — P2-2: 自适应注入决策器。

在检索到候选伪程序后、注入前做决策：
  - 低质量程序（成功率 < 30%）不注入
  - probation 程序标注"试用"
  - 低优先级程序不注入
  - 上次注入失败的程序降级注入

设计原则：
  - 零 LLM 调用，纯规则决策
  - 可开关：``YANZHITI_INJECTION_DECIDER_ENABLED=0`` 关闭
  - 失败时默认放行（不阻断注入）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional


_ENABLED = os.environ.get(
    "YANZHITI_INJECTION_DECIDER_ENABLED", "1"
) not in ("0", "false", "False")

# Thresholds
_MIN_SUCCESS_RATE = float(os.environ.get("YANZHITI_INJECT_MIN_SUCCESS_RATE", "0.3"))
_MIN_PRIORITY = float(os.environ.get("YANZHITI_INJECT_MIN_PRIORITY", "0.5"))
_MIN_USES_FOR_GATE = int(os.environ.get("YANZHITI_INJECT_MIN_USES_FOR_GATE", "3"))


class InjectAction(str, Enum):
    INJECT = "inject"
    SKIP = "skip"
    DEGRADED = "degraded"  # only inject failure lessons
    PROBATION = "probation"  # inject with warning


@dataclass
class InjectDecision:
    action: InjectAction
    reason: str
    confidence: float = 1.0


class InjectionDecider:
    """P2-2: Decides whether to inject a pseudo-program."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled and _ENABLED

    def decide(
        self,
        program: Any,
        context: Optional[dict] = None,
        last_injection_failed: bool = False,
    ) -> InjectDecision:
        """Decide whether to inject ``program``.

        Args:
            program: PseudoProgram candidate.
            context: Task context (task_type, intent, user_query).
            last_injection_failed: Whether the last injection of this
                program resulted in failure.

        Returns:
            InjectDecision with action, reason, and confidence.
        """
        if not self.enabled:
            return InjectDecision(
                action=InjectAction.INJECT,
                reason="injection decider disabled",
            )

        uses = getattr(program, "uses", 0)
        successes = getattr(program, "successes", 0)
        failures = getattr(program, "failures", 0)
        priority = getattr(program, "priority", 2.0)
        status = getattr(program, "status", "active")

        # Don't gate programs with too few uses — let them prove themselves
        if uses < _MIN_USES_FOR_GATE:
            if status == "probation":
                return InjectDecision(
                    action=InjectAction.PROBATION,
                    reason=f"program on probation (uses={uses})",
                    confidence=0.5,
                )
            return InjectDecision(
                action=InjectAction.INJECT,
                reason=f"insufficient data (uses={uses}), allowing",
            )

        # Success rate check
        success_rate = successes / max(1, uses)
        if success_rate < _MIN_SUCCESS_RATE:
            return InjectDecision(
                action=InjectAction.SKIP,
                reason=f"low success rate ({success_rate:.0%} < {_MIN_SUCCESS_RATE:.0%})",
                confidence=0.0,
            )

        # Priority check
        if priority < _MIN_PRIORITY:
            return InjectDecision(
                action=InjectAction.SKIP,
                reason=f"low priority ({priority:.1f} < {_MIN_PRIORITY:.1f})",
                confidence=0.0,
            )

        # Last injection failed → degrade
        if last_injection_failed:
            return InjectDecision(
                action=InjectAction.DEGRADED,
                reason="last injection failed, degrading to failure lessons only",
                confidence=0.3,
            )

        # Probation status
        if status == "probation":
            return InjectDecision(
                action=InjectAction.PROBATION,
                reason="program on probation, injecting with caution",
                confidence=0.6,
            )

        # Rolled back programs should not be injected
        if status == "rolled_back":
            return InjectDecision(
                action=InjectAction.SKIP,
                reason="program was rolled back",
                confidence=0.0,
            )

        # Normal injection
        confidence = min(1.0, success_rate + priority * 0.1)
        return InjectDecision(
            action=InjectAction.INJECT,
            reason=f"quality ok (success_rate={success_rate:.0%}, priority={priority:.1f})",
            confidence=confidence,
        )


# Singleton
_decider: InjectionDecider | None = None


def get_injection_decider() -> InjectionDecider:
    global _decider
    if _decider is None:
        _decider = InjectionDecider()
    return _decider
