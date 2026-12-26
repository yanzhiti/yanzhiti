# -*- coding: utf-8 -*-
"""Compare two skill scan results and report the security delta.

This module implements the ``scans compare`` capability inspired by
Codex Security: given a baseline scan and a current scan, it classifies
every finding as *new*, *fixed*, or *remaining*, so a team can see at a
glance whether a code change introduced or resolved security issues.

The stable identity key for a finding is its ``id`` (``rule_id:file_path:
line_number``), which the :class:`PatternAnalyzer` already guarantees to be
deterministic across scans.  This makes the diff robust even when finding
order or severity metadata shifts between runs.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .models import ScanResult, Severity

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ScanComparison
# ---------------------------------------------------------------------------


@dataclass
class ScanComparison:
    """The delta between a baseline scan and a current scan.

    Attributes
    ----------
    baseline_count, current_count:
        Total finding counts in each scan.
    new:
        Findings present in *current* but not in *baseline* (regressions).
    fixed:
        Findings present in *baseline* but not in *current* (resolved).
    remaining:
        Findings present in both scans (still open).
    """

    baseline_count: int = 0
    current_count: int = 0
    new: list[dict[str, Any]] = field(default_factory=list)
    fixed: list[dict[str, Any]] = field(default_factory=list)
    remaining: list[dict[str, Any]] = field(default_factory=list)

    @property
    def new_count(self) -> int:
        return len(self.new)

    @property
    def fixed_count(self) -> int:
        return len(self.fixed)

    @property
    def remaining_count(self) -> int:
        return len(self.remaining)

    @property
    def has_regressions(self) -> bool:
        """*True* if the current scan introduced any new findings."""
        return self.new_count > 0

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable summary of the comparison."""
        return {
            "baseline_count": self.baseline_count,
            "current_count": self.current_count,
            "new_count": self.new_count,
            "fixed_count": self.fixed_count,
            "remaining_count": self.remaining_count,
            "has_regressions": self.has_regressions,
            "new": self.new,
            "fixed": self.fixed,
            "remaining": self.remaining,
        }


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------


def _index_findings(result: ScanResult) -> dict[str, dict[str, Any]]:
    """Build a ``{finding.id: finding.to_dict()}`` map from a scan result."""
    index: dict[str, dict[str, Any]] = {}
    for finding in result.findings:
        index[finding.id] = finding.to_dict()
    return index


def compare_scans(
    base: ScanResult,
    current: ScanResult,
) -> ScanComparison:
    """Compare a *baseline* scan with a *current* scan.

    Parameters
    ----------
    base:
        The earlier (baseline) :class:`ScanResult`.
    current:
        The later (current) :class:`ScanResult` to diff against the baseline.

    Returns
    -------
    ScanComparison
        A structured delta with ``new`` / ``fixed`` / ``remaining`` findings.
    """
    base_index = _index_findings(base)
    current_index = _index_findings(current)

    base_ids = set(base_index)
    current_ids = set(current_index)

    new_ids = current_ids - base_ids
    fixed_ids = base_ids - current_ids
    remaining_ids = base_ids & current_ids

    comparison = ScanComparison(
        baseline_count=len(base_index),
        current_count=len(current_index),
        new=[current_index[i] for i in sorted(new_ids)],
        fixed=[base_index[i] for i in sorted(fixed_ids)],
        remaining=[current_index[i] for i in sorted(remaining_ids)],
    )

    logger.info(
        "scan compare: baseline=%d current=%d new=%d fixed=%d remaining=%d",
        comparison.baseline_count,
        comparison.current_count,
        comparison.new_count,
        comparison.fixed_count,
        comparison.remaining_count,
    )
    return comparison


_SEVERITY_ORDER = [
    Severity.CRITICAL,
    Severity.HIGH,
    Severity.MEDIUM,
    Severity.LOW,
    Severity.INFO,
    Severity.SAFE,
]


def _severity_rank(sev: Any) -> int:
    """Map a severity (enum or string) to an integer for worst-case reporting.

    Higher rank means more severe, mirroring the ordering used by
    :meth:`ScanResult.max_severity`.
    """
    if isinstance(sev, Severity):
        target = sev
    else:
        try:
            target = Severity(str(sev))
        except ValueError:
            return -1
    try:
        return len(_SEVERITY_ORDER) - _SEVERITY_ORDER.index(target)
    except ValueError:
        return -1


def worst_severity(findings: list[dict[str, Any]]) -> str | None:
    """Return the name of the highest-severity finding in *findings*, if any."""
    if not findings:
        return None
    worst = max(
        findings,
        key=lambda f: _severity_rank(f.get("severity")),
    )
    sev = worst.get("severity")
    return sev.value if isinstance(sev, Severity) else str(sev)
