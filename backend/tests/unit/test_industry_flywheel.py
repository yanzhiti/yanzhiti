# -*- coding: utf-8 -*-
"""Tests for the cross-customer industry schema flywheel (护城河补强之一).

Covers: pattern contribution, PII / fact de-identification guardrail, search
ranking and aggregation. Each test runs against an isolated YANZHITI_DATA_ROOT.
"""
# pylint: disable=redefined-outer-name

from __future__ import annotations

import pytest

from yanzhiti.agents.memory.industry_schema import (
    contribute_schema,
    get_industry_schema,
    list_industries,
    search_industry,
)


@pytest.fixture
def data_root(monkeypatch, tmp_path):
    """Isolate all flywheel storage under a temp dir."""
    root = tmp_path / "data"
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(root))
    return root


@pytest.fixture
def legal_workspace(data_root):
    """Create a workspace whose schema.md mixes workflow/preference with facts."""
    ws = data_root / "workspaces" / "acme-law"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(
        "用户偏好先让法务过目\n"
        "每次流程先起草再审批\n"
        "账号 admin 端口 22 地址北京\n",  # must be filtered as entity/fact
        encoding="utf-8",
    )
    return "acme-law"


def test_contribute_filters_facts_and_aggregates(data_root, legal_workspace):
    added = contribute_schema(legal_workspace, "legal")
    assert added == 2  # two de-identified patterns, the fact line dropped

    text = get_industry_schema("legal")
    assert "先让法务过目" in text
    assert "先起草再审批" in text
    # privacy guardrail: no entity / fact leaked into shared library
    assert "admin" not in text
    assert "22" not in text
    assert "北京" not in text


def test_contribute_missing_workspace_returns_zero(data_root):
    assert contribute_schema("does-not-exist", "legal") == 0


def test_list_and_search_industries(data_root, legal_workspace):
    contribute_schema(legal_workspace, "legal")
    assert list_industries() == ["legal"]

    hits = search_industry("legal", "审批流程")
    assert any("审批" in h for h in hits)
    # unrelated query yields nothing
    assert search_industry("legal", "zzzqqq") == []


def test_aggregation_frequency_on_repeat_contribute(data_root, tmp_path):
    ws = data_root / "workspaces" / "w"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(
        "每次流程先起草再审批\n", encoding="utf-8"
    )
    assert contribute_schema("w", "legal") == 1
    # second contribute of the same pattern must NOT add a new line
    assert contribute_schema("w", "legal") == 0

    text = get_industry_schema("legal")
    # frequency counter incremented to 2 (file header must not be re-ingested)
    assert "2\t流程先起草再审批" in text
    # header line is never treated as a data row
    data_lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    assert all("Industry aggregated schema" not in ln for ln in data_lines)
    assert len(data_lines) == 1


def test_get_industry_schema_missing_is_empty(data_root):
    assert get_industry_schema("unknown") == ""


def _make_workspace(data_root, name, text):
    ws = data_root / "workspaces" / name
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "schema.md").write_text(text, encoding="utf-8")
    return name


def test_cross_customer_flywheel_closed_loop(data_root):
    """A realistic closed loop: two customers contribute de-identified patterns,
    the shared industry library aggregates them, search surfaces the accumulated
    knowledge, and metrics track hit-rate / SOP uplift.
    """
    from yanzhiti.agents.memory.industry_metrics import (
        get_industry_metrics,
        record_industry_hit,
        record_sop_uplift,
    )

    # Customer A (legal) and Customer B (legal) — independent workspaces
    _make_workspace(
        data_root,
        "acme-law",
        "用户偏好先让法务过目\n每次流程先起草再审批\n账号 a1 端口 22\n",
    )
    _make_workspace(
        data_root,
        "beta-law",
        "用户偏好双人复核\n每次流程需法务确认\n账号 b2 地址上海\n",
    )

    added_a = contribute_schema("acme-law", "legal")
    added_b = contribute_schema("beta-law", "legal")
    # both contribute 2 de-identified patterns (1 preference + 1 workflow); facts filtered
    assert added_a == 2 and added_b == 2

    lib = get_industry_schema("legal")
    # facts never leak into the shared library
    assert "a1" not in lib and "b2" not in lib and "上海" not in lib

    # a third customer queries the accumulated industry knowledge
    hits = search_industry("legal", "合同审批流程")
    assert any("审批" in h or "法务" in h for h in hits)

    # flywheel metrics: a search hit + an SOP efficiency uplift are recorded
    record_industry_hit("legal", True)
    record_sop_uplift("legal", 0.18)
    metrics = get_industry_metrics()
    # get_industry_metrics() keys results by industry name
    assert metrics["legal"]["hit_total"] >= 1
    assert metrics["legal"]["hit_rate"] == 1.0
    assert metrics["legal"]["uplift"] >= 0.18

