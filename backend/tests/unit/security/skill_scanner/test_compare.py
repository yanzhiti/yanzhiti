# -*- coding: utf-8 -*-
"""Tests for the scans-compare delta capability."""
# pylint: disable=redefined-outer-name,unused-argument
import copy

import pytest

from yanzhiti.security.skill_scanner.compare import (
    ScanComparison,
    compare_scans,
    worst_severity,
)
from yanzhiti.security.skill_scanner.models import (
    Finding,
    ScanResult,
    Severity,
    ThreatCategory,
)


def _finding(fid: str, severity: Severity = Severity.HIGH) -> Finding:
    return Finding(
        id=fid,
        rule_id=fid.split(":")[0],
        category=ThreatCategory.COMMAND_INJECTION,
        severity=severity,
        title="finding",
        description="desc",
        file_path="file.py",
        line_number=int(fid.split(":")[-1]),
        analyzer="pattern",
    )


def _result(*fids: str) -> ScanResult:
    return ScanResult(
        skill_name="s",
        skill_directory="/tmp/s",
        findings=[_finding(f) for f in fids],
    )


def test_no_change_reports_remaining_only():
    base = _result("r1:file.py:1", "r2:file.py:2")
    current = _result("r1:file.py:1", "r2:file.py:2")
    cmp = compare_scans(base, current)
    assert cmp.new_count == 0
    assert cmp.fixed_count == 0
    assert cmp.remaining_count == 2
    assert cmp.has_regressions is False


def test_new_and_fixed_classified():
    base = _result("r1:file.py:1")
    current = _result("r2:file.py:5")
    cmp = compare_scans(base, current)
    assert cmp.new_count == 1
    assert cmp.fixed_count == 1
    assert cmp.remaining_count == 0
    assert cmp.has_regressions is True
    assert cmp.new[0]["id"] == "r2:file.py:5"
    assert cmp.fixed[0]["id"] == "r1:file.py:1"


def test_fixed_finding_disappears():
    base = _result("r1:file.py:1", "r2:file.py:2")
    current = _result("r1:file.py:1")
    cmp = compare_scans(base, current)
    assert cmp.new_count == 0
    assert cmp.fixed_count == 1
    assert cmp.remaining_count == 1
    assert cmp.has_regressions is False


def test_empty_baseline_all_current_are_new():
    base = _result()
    current = _result("r1:file.py:1")
    cmp = compare_scans(base, current)
    assert cmp.new_count == 1
    assert cmp.fixed_count == 0
    assert cmp.has_regressions is True


def test_compare_dicts_roundtrip_via_to_dict():
    base = _result("r1:file.py:1")
    current = _result("r1:file.py:1", "r3:file.py:9")
    from yanzhiti.security.skill_scanner import compare_scan_dicts

    cmp = compare_scan_dicts(base.to_dict(), current.to_dict())
    assert cmp.remaining_count == 1
    assert cmp.new_count == 1
    assert cmp.new[0]["id"] == "r3:file.py:9"


def test_worst_severity_picks_critical():
    findings = [
        {"severity": Severity.LOW},
        {"severity": Severity.CRITICAL},
        {"severity": Severity.HIGH},
    ]
    assert worst_severity(findings) == "CRITICAL"


def test_worst_severity_empty_is_none():
    assert worst_severity([]) is None


def test_comparison_to_dict_structure():
    base = _result("r1:file.py:1")
    current = _result("r2:file.py:5")
    d = compare_scans(base, current).to_dict()
    assert set(d) >= {
        "baseline_count",
        "current_count",
        "new_count",
        "fixed_count",
        "remaining_count",
        "has_regressions",
        "new",
        "fixed",
        "remaining",
    }
