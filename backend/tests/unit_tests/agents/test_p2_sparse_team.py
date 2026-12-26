# -*- coding: utf-8 -*-
"""蓝图 P2-G 团队级稀疏激活降本：spawn_sparse_team 端到端验证。"""

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.scenario_router import Candidate, ScenarioRouter  # noqa: E402
from yanzhiti.app.multi_agent_manager import MultiAgentManager  # noqa: E402


def _make_manager(candidates, started):
    """构造一个 stub MultiAgentManager：route_expert 真实、get_agent 记录启动。"""
    m = MultiAgentManager.__new__(MultiAgentManager)
    m.build_expert_router = lambda: ScenarioRouter(candidates=candidates)
    # 记录实际被启动的 agent
    started.clear()

    async def fake_get_agent(aid):
        started.add(aid)
        return object()

    m.get_agent = fake_get_agent
    return m


def test_spawn_sparse_team_activates_subset():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "1"
    started = set()
    cands = [
        Candidate("coder", "工程 代码 python", ["py"]),
        Candidate("analyst", "分析 数据 sql", ["sql"]),
        Candidate("writer", "写作 文案", ["copy"]),
        Candidate("ops", "运维 sre k8s", ["k8s"]),
    ]
    m = _make_manager(cands, started)
    result = asyncio.run(m.spawn_sparse_team("帮我写 python 代码并做数据分析"))
    # 应只启动 top-k=3 子集（coder/analyst/writer），不启动 ops
    assert result.get("ops") is None, "ops 不应被启动"
    assert "coder" in started and "analyst" in started
    assert "ops" not in started, "稀疏激活应跳过不相关 agent"


def test_spawn_sparse_team_fallback_when_routing_disabled():
    os.environ["YANZHITI_SPARSE_ROUTING_ENABLED"] = "0"
    started = set()
    cands = [Candidate("coder", "工程 代码", ["py"]), Candidate("writer", "写作", ["copy"])]
    m = _make_manager(cands, started)
    # stub 全量启动，验证 fallback 确实走了全量分支
    async def fake_start_all():
        for aid in ("coder", "writer"):
            started.add(aid)
        return {"coder": True, "writer": True}

    m.start_all_configured_agents = fake_start_all
    result = asyncio.run(m.spawn_sparse_team("随便聊聊"))
    # 稀疏路由关闭 → 回退全量启动
    assert result.get("coder") and result.get("writer")
    assert started == {"coder", "writer"}


if __name__ == "__main__":
    test_spawn_sparse_team_activates_subset()
    test_spawn_sparse_team_fallback_when_routing_disabled()
    print("ALL P2 SPARSE TEAM TESTS PASSED")
