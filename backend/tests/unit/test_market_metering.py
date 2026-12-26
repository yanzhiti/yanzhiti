# -*- coding: utf-8 -*-
"""Tests for market usage metering (护城河补强之三: 可计费生态入口).

Covers: usage recording, aggregation by skill / industry / mode, and
success-rate derivation that a result-share billing model can later reuse.
"""
# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest

from yanzhiti.market.metering import get_metrics, record_usage


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    root = tmp_path / "data"
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(root))
    return root


def test_record_and_aggregate(data_root):
    record_usage("contract-approval", "u1", "legal", "sop", True)
    record_usage("contract-approval", "u2", "legal", "sop", False)
    record_usage("some-tool", "u3", None, "tool", True)

    m = get_metrics()
    assert m["total"] == 3
    assert m["by_skill"]["contract-approval"] == 2
    assert m["by_skill"]["some-tool"] == 1
    assert m["by_industry"]["legal"] == 2
    assert m["by_industry"]["(none)"] == 1
    assert m["by_mode"]["sop"] == 2
    assert m["by_mode"]["tool"] == 1
    # 2 of 3 outcomes are True
    assert m["success_rate"] == pytest.approx(2 / 3)


def test_empty_metrics_when_no_records(data_root):
    m = get_metrics()
    assert m["total"] == 0
    assert m["success_rate"] == 0.0
    assert m["by_skill"] == {}


def test_emergence_billing_is_recorded_and_aggregated(data_root):
    from yanzhiti.market.metering import BillingMode

    record_usage("swarm-research", "u1", "finance", "sop", True,
                 billing=BillingMode.EMERGENCE.value, emergence_score=0.8)
    record_usage("swarm-research", "u2", "finance", "sop", True,
                 billing=BillingMode.EMERGENCE.value, emergence_score=0.6)
    # a plain per-call task (no emergence)
    record_usage("some-tool", "u3", None, "tool", True,
                 billing=BillingMode.PER_CALL.value)

    m = get_metrics()
    assert m["by_billing"][BillingMode.EMERGENCE.value] == 2
    assert m["by_billing"][BillingMode.PER_CALL.value] == 1
    assert m["emergence_volume"] == 2
    assert m["avg_emergence"] == pytest.approx((0.8 + 0.6) / 2)
