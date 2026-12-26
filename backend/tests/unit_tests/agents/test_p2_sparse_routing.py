# -*- coding: utf-8 -*-
"""P2-G 团队级稀疏激活端到端验证（零依赖，不依赖 app 全栈）。

验证闭环：ScenarioRouter 对候选专家打分排序 -> route_agents 稀疏截断激活子集。
"""

import sys
from pathlib import Path

# 允许以 src/ 为根导入
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.scenario_router import Candidate, ScenarioRouter  # noqa: E402
from yanzhiti.agents.sparse_routing import route_agents, route  # noqa: E402


def _build_router() -> ScenarioRouter:
    candidates = [
        Candidate(agent_id="coder", description="工程 代码 架构",
                  abilities=["python", "backend"]),
        Candidate(agent_id="analyst", description="分析 诊断 数据",
                  abilities=["sql", "statistics"]),
        Candidate(agent_id="writer", description="写作 文案 报告",
                  abilities=["copywriting"]),
        Candidate(agent_id="ops", description="运维 应急 sre",
                  abilities=["k8s", "incident"]),
    ]
    return ScenarioRouter(candidates=candidates)


def test_scenario_router_ranks_candidates():
    router = _build_router()
    res = router.route("帮我写一个 python 后端服务")
    assert res.ranked, "router 应产出 ranked 排序"
    assert res.ranked[0][0] == "coder", f"coding 查询应首选 coder，实得 {res.ranked}"
    # 分数降序
    scores = [s for _, s in res.ranked]
    assert scores == sorted(scores, reverse=True)


def test_route_agents_sparse_truncation():
    router = _build_router()
    res = router.route("帮我写一个 python 后端服务并进行数据分析")
    ranked = res.ranked
    # 默认 top_k=3 截断
    activated = route_agents(ranked, top_k=2, min_score=0.0)
    assert len(activated) == 2, f"top_k=2 应激活 2 个，实得 {activated}"
    assert activated[0] == "coder"
    # 阈值过滤：高分才激活
    activated_strict = route_agents(ranked, top_k=3, min_score=1.0)
    assert all(
        score >= 1.0
        for aid, score in ranked if aid in activated_strict
    )
    # 全过滤返回空
    assert route_agents(ranked, top_k=3, min_score=99.0) == []


def test_route_agents_empty_input():
    assert route_agents([]) == []
    assert route_agents(None) == []  # type: ignore


def test_single_agent_route_still_works():
    # 单 agent 专家门控（P2-G 原形态）不回归
    d = route("帮我调试一段报错的代码")
    assert "coding" in d.activated
    assert d.hint


if __name__ == "__main__":
    test_scenario_router_ranks_candidates()
    test_route_agents_sparse_truncation()
    test_route_agents_empty_input()
    test_single_agent_route_still_works()
    print("ALL P2-G E2E TESTS PASSED")
