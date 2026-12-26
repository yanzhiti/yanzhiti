# -*- coding: utf-8 -*-
"""Tests for bucket-brigade credit assignment (Hayekian decentralised reward)."""

from __future__ import annotations

import pytest

from yanzhiti.market.bucket_brigade import AgentStep, BucketBrigade, SettlementReport


class _FakeGene:
    """Duck-typed GeneRuntime: records priority bumps per rule/locus."""

    def __init__(self):
        self.bumps = {}

    def bump_priority(self, rule_id, delta=0.0):
        self.bumps[rule_id] = self.bumps.get(rule_id, 0.0) + delta


class _FakeEco:
    """Duck-typed MemoryEcology: records starve/contradict calls."""

    def __init__(self):
        self.contradicted = []
        self.starved = []

    def contradict(self, agent_id):
        self.contradicted.append(agent_id)

    def starve(self, agent_id):
        self.starved.append(agent_id)


def _trace():
    return [
        AgentStep(agent_id="planner", action="plan", contributed=1.0),
        AgentStep(agent_id="researcher", action="search", contributed=1.0),
        AgentStep(agent_id="writer", action="draft", contributed=1.0),
    ]


def test_success_flows_reward_backwards_and_bumps_gene_priority():
    gene = _FakeGene()
    bb = BucketBrigade(gene_runtime=gene, decay_factor=0.5, reward_scale=1.0)
    report = bb.settle("t1", _trace(), success=True, reward=1.0)

    assert isinstance(report, SettlementReport)
    assert report.success is True
    # the last step (closest to outcome) gets the largest share; earlier steps
    # decay geometrically (4:2:1 for decay=0.5). Total must equal the reward.
    by_agent = dict(report.rewarded)
    assert by_agent["writer"] > by_agent["researcher"] > by_agent["planner"]
    assert by_agent["writer"] / by_agent["researcher"] == pytest.approx(2.0, rel=1e-2)
    assert by_agent["researcher"] / by_agent["planner"] == pytest.approx(2.0, rel=1e-2)
    assert report.total_distributed == pytest.approx(1.0)
    # gene priority was bumped for the action each step performed, in same ratio
    assert gene.bumps["draft"] > gene.bumps["search"] > gene.bumps["plan"]
    assert gene.bumps["draft"] / gene.bumps["search"] == pytest.approx(2.0, rel=1e-2)


def test_failure_penalizes_whole_trail_and_starves_ecology():
    eco = _FakeEco()
    bb = BucketBrigade(memory_ecology=eco, penalty_scale=1.0)
    report = bb.settle("t1", _trace(), success=False)

    assert report.success is False
    assert len(report.penalized) == 3
    # every agent on a dead-end trail is penalised
    assert set(a for a, _ in report.penalized) == {"planner", "researcher", "writer"}
    # the ecology was told these agents led the system astray
    assert set(eco.contradicted) == {"planner", "researcher", "writer"}


def test_empty_trace_is_safe():
    bb = BucketBrigade()
    rep = bb.settle("t", [], success=True)
    assert rep.total_distributed == 0.0
    assert rep.rewarded == []


def test_reward_never_exceeds_total():
    gene = _FakeGene()
    bb = BucketBrigade(gene_runtime=gene, decay_factor=1.0, reward_scale=2.0)
    # decay=1.0 means every step would get full reward; must be capped at total
    rep = bb.settle("t", _trace(), success=True, reward=1.0)
    assert rep.total_distributed <= 1.0 + 1e-9
