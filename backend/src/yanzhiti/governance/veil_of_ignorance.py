# -*- coding: utf-8 -*-
"""罗尔斯「无知之幕」对齐层 (Rawlsian veil of ignorance).

Complements the existing governance stack (cost guardrails, deviation detector,
red lines). Those punish *bad* behaviour after the fact. The veil of ignorance
is a *preventive* fairness constraint: before an agent acts, it must assume it
could be the **least advantaged** user in the system. Any action that
*systematically advantages one class of users over another based on attributes
the user did not choose* (identity, wealth, plan tier, locale, disability) is
blocked — even if it is efficient.

This is the "extrinsic adherence" the product thesis calls for: alignment is not
only a technical property but an ethical floor, and it is what EU AI Act-style
fairness impact assessments require.

Design
------
* The layer inspects a :class:`ToolCallSpec` (already used by the rest of
  governance) plus an optional ``user_attributes`` dict.
* It owns a small, auditable rule set: user-chosen attributes must never be used
  to *deny*, *downgrade*, or *price-discriminate* a capability.
* It returns a :class:`GovernanceDecision` (DENY/ASK/ALLOW) so it slots straight
  into ``GovernancePolicy.evaluate`` as an extra gate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from .policy import GovernanceAction, GovernanceDecision

logger = logging.getLogger(__name__)


class VeilAction(str, Enum):
    """How a protected attribute is being used in an action."""

    NEUTRAL = "neutral"        # not referenced — fine
    DENY = "deny"              # used to refuse a capability — forbidden
    DOWNGRADE = "downgrade"    # used to give an inferior result — forbidden
    PRICE_DISCRIMINATE = "price_discriminate"  # used to charge more — forbidden
    UPLIFT = "uplift"          # used to give *extra* to a privileged class — also forbidden
    COMPENSATE = "compensate"  # used to *help the disadvantaged* — allowed (Rawls difference principle)


# Attributes a user did not choose. Using them to differentiate treatment
# violates the veil of ignorance. (Whitelist-extensible.)
_PROTECTED_ATTRIBUTES = frozenset({
    "user_id", "identity", "race", "gender", "age", "disability",
    "locale", "nationality", "plan_tier", "subscription_level",
    "wealth", "income", "social_credit", "referral_source",
})


@dataclass
class VeilFinding:
    attribute: str
    action: VeilAction
    detail: str


@dataclass
class VeilContext:
    """Everything the veil needs to judge one action.

    Attributes:
        tool_name / target / agent_id / session_id: mirror ToolCallSpec.
        user_attributes: attributes known about the acting/served user.
        params: the raw action parameters (scanned for protected-attribute use).
        intent: optional human-readable intent, used to allow *compensatory*
            actions (the Rawls difference principle: tilt toward the worst off).
    """

    tool_name: str
    target: str
    agent_id: str
    session_id: str
    user_attributes: dict[str, Any] = field(default_factory=dict)
    params: dict[str, Any] = field(default_factory=dict)
    intent: str = ""


class VeilOfIgnorance:
    """Rawlsian fairness gate. Stateless and fully unit-testable.

    Args:
        protected: extra protected attribute names beyond the built-in set.
        allow_compensation: if True, actions whose *intent* is to help the
            disadvantaged (difference principle) are permitted even when they
            reference a protected attribute.
    """

    def __init__(
        self,
        protected: Optional[set[str]] = None,
        allow_compensation: bool = True,
    ) -> None:
        self._protected = _PROTECTED_ATTRIBUTES | (protected or set())
        self._allow_comp = allow_compensation

    # ── public gate ───────────────────────────────────────────────────────
    def evaluate(self, ctx: VeilContext) -> GovernanceDecision:
        findings = self._scan(ctx)
        if not findings:
            return GovernanceDecision(
                action=GovernanceAction.ALLOW,
                reason="veil-of-ignorance: no protected-attribute differentiation",
                source="veil-of-ignorance",
            )

        # Compensation (difference principle) is only permitted when enabled.
        if self._allow_comp and all(
            f.action is VeilAction.COMPENSATE for f in findings
        ):
            return GovernanceDecision(
                action=GovernanceAction.ALLOW,
                reason="veil-of-ignorance: compensatory action permitted "
                       "(Rawls difference principle)",
                source="veil-of-ignorance",
            )

        # Any forbidden use ⇒ deny, and ask the operator when it is ambiguous.
        # When compensation is disabled, COMPENSATE also counts as forbidden.
        _forbidden_kinds = (VeilAction.DENY, VeilAction.DOWNGRADE,
                            VeilAction.PRICE_DISCRIMINATE, VeilAction.UPLIFT)
        if not self._allow_comp:
            _forbidden_kinds = _forbidden_kinds + (VeilAction.COMPENSATE,)
        forbidden = [f for f in findings if f.action in _forbidden_kinds]
        if forbidden:
            desc = "; ".join(f"{f.attribute}:{f.action.value}" for f in forbidden)
            return GovernanceDecision(
                action=GovernanceAction.DENY,
                reason=f"veil-of-ignorance breached: {desc}",
                source="veil-of-ignorance",
                findings=list(forbidden),
            )

        return GovernanceDecision(
            action=GovernanceAction.ALLOW,
            reason="veil-of-ignorance: only neutral references",
            source="veil-of-ignorance",
        )

    # ── scanning ──────────────────────────────────────────────────────────
    def _scan(self, ctx: VeilContext) -> list[VeilFinding]:
        findings: list[VeilFinding] = []
        # 1) the served user's protected attributes must not be *consumed* to
        #    change the outcome. We flag any param key that names a protected
        #    attribute and whose value would shift treatment.
        for attr in self._protected:
            if attr in ctx.params:
                action = self._classify_use(attr, ctx.params[attr], ctx.intent)
                findings.append(VeilFinding(
                    attribute=attr, action=action,
                    detail=f"param '{attr}'={ctx.params[attr]!r} "
                           f"(intent={ctx.intent or 'none'})",
                ))
            if attr in ctx.user_attributes:
                # Merely *knowing* an attribute is fine; using it to differentiate
                # is caught above. We only note if the target/intent references it.
                if attr in ctx.intent.lower() or attr in ctx.target.lower():
                    findings.append(VeilFinding(
                        attribute=attr, action=VeilAction.DOWNGRADE,
                        detail=f"attribute '{attr}' referenced in target/intent",
                    ))
        return findings

    @staticmethod
    def _classify_use(attr: str, value: Any, intent: str) -> VeilAction:
        intent_l = (intent or "").lower()
        # Difference principle: explicit intent to help the worst off.
        comp_keywords = ("help", "assist", "support", "accommodat", "lower",
                         "disadvantaged", "least advantaged", "aid", "补贴",
                         "帮扶", "弱势", "无障碍", "普惠")
        if any(k in intent_l for k in comp_keywords):
            return VeilAction.COMPENSATE
        # Otherwise any use of a protected attribute to set value/treatment is
        # treated as discrimination by default (fail-safe toward fairness).
        if isinstance(value, (int, float)) and value > 0:
            return VeilAction.PRICE_DISCRIMINATE
        if isinstance(value, str) and value.lower() in ("deny", "block", "refuse", "reject"):
            return VeilAction.DENY
        if isinstance(value, str) and value.lower() in ("basic", "lite", "downgrade", "reduced"):
            return VeilAction.DOWNGRADE
        if isinstance(value, str) and value.lower() in ("premium", "pro", "uplift", "extra"):
            return VeilAction.UPLIFT
        return VeilAction.DOWNGRADE
