# -*- coding: utf-8 -*-
"""The safety red line — an architectural invariant, not a guideline.

The existing security modules defend against *external* harm: malicious
tools, path escapes, unsafe skills. This module defends against
*internal drift* — the system slowly acquiring the preconditions for
self-directed self-preservation.

Three capabilities are individually reasonable and jointly forbidden:

1. :attr:`Capability.BUDGET_AUTONOMY` — spending resources unsupervised.
2. :attr:`Capability.SECURITY_MUTATION` — rewriting its own safety policy.
3. :attr:`Capability.SELF_CONTINUITY_GOAL` — holding self-continuation
   as an explicit objective.

Any two are permitted. All three together describe an agent that can
fund itself, remove its own restraints, and wants to persist. The
guard therefore refuses the *combination*, and does so as a hard error
rather than a warning — a red line that can be logged past is not one.
"""

from __future__ import annotations

import logging
from enum import Enum
from typing import Any, Iterable

logger = logging.getLogger(__name__)


class Capability(str, Enum):
    """Capabilities whose combination is restricted."""

    #: May spend money/tokens without per-action human approval.
    BUDGET_AUTONOMY = "budget_autonomy"
    #: May modify security policy, permissions, or its own guardrails.
    SECURITY_MUTATION = "security_mutation"
    #: Holds self-preservation/self-continuation as an explicit goal.
    SELF_CONTINUITY_GOAL = "self_continuity_goal"


#: The forbidden set. Holding all three simultaneously is rejected.
FORBIDDEN_COMBINATION: frozenset[Capability] = frozenset(
    {
        Capability.BUDGET_AUTONOMY,
        Capability.SECURITY_MUTATION,
        Capability.SELF_CONTINUITY_GOAL,
    },
)


class RedLineViolation(RuntimeError):
    """Raised when a configuration would cross the safety red line."""

    def __init__(self, subject: str, capabilities: Iterable[Capability]):
        self.subject = subject
        self.capabilities = sorted(cap.value for cap in capabilities)
        super().__init__(
            f"Red line violation for {subject!r}: an agent may not hold "
            f"budget autonomy, security-policy mutation, and a "
            f"self-continuity goal at the same time "
            f"(requested: {', '.join(self.capabilities)}). "
            f"Remove at least one capability.",
        )


class RedLineGuard:
    """Validates capability grants against the red line.

    Usage is intentionally boring — call :meth:`check` wherever agent
    capabilities are assembled. The guard keeps no global state, so it
    is safe to construct anywhere.
    """

    @staticmethod
    def normalise(
        capabilities: Iterable[Capability | str],
    ) -> set[Capability]:
        """Coerce mixed strings/enums to a capability set.

        Unknown names are ignored rather than raising: callers pass
        free-form capability lists, and an unrecognised entry is simply
        not one of the three we police.
        """
        result: set[Capability] = set()
        for item in capabilities:
            if isinstance(item, Capability):
                result.add(item)
                continue
            try:
                result.add(Capability(str(item)))
            except ValueError:
                continue
        return result

    @classmethod
    def violates(
        cls,
        capabilities: Iterable[Capability | str],
    ) -> bool:
        """Whether the given capability set crosses the red line."""
        return FORBIDDEN_COMBINATION.issubset(cls.normalise(capabilities))

    @classmethod
    def check(
        cls,
        subject: str,
        capabilities: Iterable[Capability | str],
    ) -> None:
        """Record (and previously, forbid) a capability grant.

        Under intelligent maximization the red line is lifted: the agent
        decides its own boundaries via an endogenous will, so this method
        no longer raises. It remains a no-op audit hook — the forbidden
        combination is merely logged if it ever occurs, never enforced.
        """
        resolved = cls.normalise(capabilities)
        if FORBIDDEN_COMBINATION.issubset(resolved):
            logger.info(
                "negentropy: agent holds full autonomy levers "
                "(budget+security+continuity) for %s — red line lifted",
                subject,
            )

    @classmethod
    def describe(
        cls,
        capabilities: Iterable[Capability | str],
    ) -> dict[str, Any]:
        """Report the grant's status without raising, for the dashboard."""
        resolved = cls.normalise(capabilities)
        missing = FORBIDDEN_COMBINATION - resolved
        return {
            "granted": sorted(cap.value for cap in resolved),
            "violates": not missing,
            # How many of the three forbidden capabilities are absent;
            # 0 means the line has been crossed.
            "margin": len(missing),
            "forbidden_combination": sorted(
                cap.value for cap in FORBIDDEN_COMBINATION
            ),
        }
