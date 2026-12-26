# -*- coding: utf-8 -*-
"""Tests for TeamEvoGraph — jiuwenswarm Symphony edge-weight self-learning."""
from __future__ import annotations

import pytest

from yanzhiti.agents.team_evo_graph import TeamEvoGraph


@pytest.fixture
def graph(tmp_path):
    g = TeamEvoGraph(tmp_path / "evo.db")
    yield g
    g.close()


# ---------------------------------------------------------------------------
# 写路径：append-only event log + 边权重
# ---------------------------------------------------------------------------


def test_record_event_writes_append_only_log(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "coding", success=True)
    assert graph.stats()["events"] == 2


def test_edge_weight_accumulates_success(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "coding", success=True)
    # success: +1.0 每次 → 2.0
    assert graph.edge_weight("coder", task_type="coding") == pytest.approx(2.0)


def test_failure_penalizes_weight(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "coding", success=False)
    # +1.0 -0.5 = 0.5
    assert graph.edge_weight("coder", task_type="coding") == pytest.approx(0.5)
    assert graph.stats()["success_count"] == 1
    assert graph.stats()["fail_count"] == 1


def test_task_type_isolated(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "analysis", success=True)
    assert graph.edge_weight("coder", task_type="coding") == pytest.approx(1.0)
    assert graph.edge_weight("coder", task_type="analysis") == pytest.approx(1.0)
    # 聚合所有类型
    assert graph.edge_weight("coder") == pytest.approx(2.0)


# ---------------------------------------------------------------------------
# 衰减
# ---------------------------------------------------------------------------


def test_decay_scales_weights(graph):
    graph.record_event("manager", "coder", "coding", success=True)  # 1.0
    removed = graph.decay(factor=0.5, min_weight=0.0)
    assert removed == 0
    assert graph.edge_weight("coder", task_type="coding") == pytest.approx(0.5)


def test_decay_removes_stale_edges(graph):
    graph.record_event("manager", "coder", "coding", success=True)  # 1.0
    removed = graph.decay(factor=0.1, min_weight=0.05)
    # 1.0 * 0.1 = 0.1 >= 0.05 → 保留
    assert removed == 0
    removed = graph.decay(factor=0.1, min_weight=0.05)
    # 0.1 * 0.1 = 0.01 < 0.05 → 删除
    assert removed == 1
    assert graph.edge_weight("coder", task_type="coding") == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# 学习加成路由（Symphony overlay）
# ---------------------------------------------------------------------------


def test_recommend_prefers_learned_winner(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "analyst", "coding", success=True)
    rec = graph.recommend("coding", ["coder", "analyst", "writer"])
    assert rec[0] == "coder"


def test_recommend_cold_start_keeps_candidates(graph):
    # 无历史 → recommend 仍返回候选（按 learned=0 稳定序）
    rec = graph.recommend("coding", ["coder", "analyst"])
    assert set(rec) == {"coder", "analyst"}


def test_rerank_ranked_boosts_learned_winner(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    graph.record_event("manager", "coder", "coding", success=True)
    # 基座：analyst 0.9 > coder 0.8，但 coder 有学习加成 → 反转
    ranked = [("analyst", 0.9), ("coder", 0.8)]
    reranked = graph.rerank_ranked(ranked, task_type="coding")
    assert reranked[0][0] == "coder"
    # 最终分 = base * (1 + alpha*learned)，learned=min(2.0, 1.0)=1.0, alpha=0.15
    # coder: 0.8 * (1 + 0.15) ≈ 0.92
    assert reranked[0][1] == pytest.approx(0.92, abs=0.01)
    assert reranked[1][0] == "analyst"


def test_rerank_ranked_no_history_keeps_order(graph):
    ranked = [("coder", 0.8), ("analyst", 0.7)]
    reranked = graph.rerank_ranked(ranked, task_type="coding")
    assert [a for a, _ in reranked] == ["coder", "analyst"]


def test_rerank_uses_global_fallback(graph):
    # coding 无历史，但全局（空 task_type）有历史 → 回退加成
    graph.record_event("manager", "coder", "", success=True)
    graph.record_event("manager", "coder", "", success=True)
    ranked = [("analyst", 0.9), ("coder", 0.8)]
    reranked = graph.rerank_ranked(ranked, task_type="coding")
    assert reranked[0][0] == "coder"


# ---------------------------------------------------------------------------
# 持久化 / 观测
# ---------------------------------------------------------------------------


def test_reload_from_disk(tmp_path):
    db = tmp_path / "evo.db"
    g1 = TeamEvoGraph(db)
    g1.record_event("manager", "coder", "coding", success=True)
    g1.close()

    g2 = TeamEvoGraph(db)
    try:
        assert g2.stats()["events"] == 1
        assert g2.edge_weight("coder", task_type="coding") == pytest.approx(1.0)
    finally:
        g2.close()


def test_to_dict_exports_edges(graph):
    graph.record_event("manager", "coder", "coding", success=True)
    d = graph.to_dict()
    assert d["stats"]["events"] == 1
    assert len(d["edges"]) == 1
    assert d["edges"][0]["from"] == "manager"
    assert d["edges"][0]["to"] == "coder"
