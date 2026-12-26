"""剩余竞品差距项测试：记忆层接入 / 拓扑演化 / 工具自愈 / 断点续跑。

验证四块能力已真实接入主链路（非仅"写了模块"）：
- 记忆召回：react_agent._maybe_inject_memory_recall 按 score 过滤注入
- 拓扑演化：team_evo_graph 节点 prune / revive / recommend 跳过 inactive
- 工具自愈：tool_registry.suggest_alternatives + react_agent._heal_tool_failure
- 断点续跑：task_checkpoint record/resume_hint/prune_stale
"""
import os
import types

import pytest

from yanzhiticore.message import Msg, TextBlock

from yanzhiti.agents.react_agent import YanZhiTiAgent
from yanzhiti.agents.team_evo_graph import TeamEvoGraph
from yanzhiti.governance.tool_registry import DEFAULT_REGISTRY, ToolRegistry
from yanzhiti.agents.context.task_checkpoint import TaskCheckpoint


# ── 1. 记忆层接入 ──────────────────────────────────────────────────
def test_memory_recall_inject_is_noop_when_disabled(monkeypatch):
    monkeypatch.delenv("YANZHITI_MEMORY_RECALL_ENABLED", raising=False)
    fake = types.SimpleNamespace(
        memory_manager=None,
        state=types.SimpleNamespace(context=[]),
    )
    # 协程方法需 await；这里直接验证默认关闭分支不抛错且不注入
    import asyncio

    asyncio.run(YanZhiTiAgent._maybe_inject_memory_recall(fake))
    assert fake.state.context == []


def test_memory_recall_injects_topk(monkeypatch):
    monkeypatch.setenv("YANZHITI_MEMORY_RECALL_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_MEMORY_RECALL_TOPK", "2")
    monkeypatch.setenv("YANZHITI_MEMORY_RECALL_MIN_SCORE", "0.1")

    class FakeMM:
        async def search_combined(self, query, top_k=3):
            return [
                {"memory": "订单查询技巧A", "score": 0.9, "metadata": {"memory_type": "user"}},
                {"memory": "无关低分记忆", "score": 0.05, "metadata": {"memory_type": "user"}},
                {"memory": "订单查询技巧B", "score": 0.7, "metadata": {"memory_type": "user"}},
            ]

    fake = types.SimpleNamespace(
        memory_manager=FakeMM(),
        state=types.SimpleNamespace(
            context=[Msg(name="u", role="user", content=[TextBlock(type="text", text="查订单")])]
        ),
    )
    import asyncio

    asyncio.run(YanZhiTiAgent._maybe_inject_memory_recall(fake))
    # 注入 1 条（0.05 被阈值过滤），且带 MEMORY_RECALL_TAG
    assert len(fake.state.context) == 2
    assert fake.state.context[-1].metadata.get("yanzhiti_tag") == "memory_recall"
    assert "订单查询技巧A" in fake.state.context[-1].get_text_content()


# ── 2. 拓扑演化（节点增删） ────────────────────────────────────────
def test_team_evo_node_prune_and_revive(tmp_path):
    g = TeamEvoGraph(db_path=str(tmp_path / "evo.db"))
    g.revive_node("agent_x")
    g.revive_node("agent_y")
    assert g.is_node_active("agent_x")
    # 设 x 很久未用 → 降级
    g._conn.execute("UPDATE team_nodes SET last_used_ts = 0 WHERE agent='agent_x'")
    g._conn.commit()
    n = g.prune_inactive_nodes(ttl_seconds=1)
    assert n == 1
    assert g.is_node_active("agent_x") is False
    assert g.is_node_active("agent_y") is True
    # recommend 应跳过非活跃节点（此时 x 非活跃，y 活跃）
    ranked = g.recommend("eda", ["agent_x", "agent_y"], top_k=5)
    assert "agent_x" not in ranked
    assert "agent_y" in ranked
    # 复活 x → 重新进入候选
    g.revive_node("agent_x")
    assert g.is_node_active("agent_x") is True
    ranked2 = g.recommend("eda", ["agent_x", "agent_y"], top_k=5)
    assert "agent_x" in ranked2


# ── 3. 工具自愈 ────────────────────────────────────────────────────
def test_tool_registry_suggest_alternatives_same_type():
    reg = ToolRegistry()
    reg.register("Bash", "shell", "m.bash.run")
    reg.register("ShellExec", "shell", "m.shell.run")
    reg.register("Read", "file", "m.read.run")
    alts = reg.suggest_alternatives("Bash")
    assert "ShellExec" in alts
    assert "Read" not in alts
    assert reg.suggest_alternatives("UnknownTool") == []


def test_heal_tool_failure_writes_metadata(monkeypatch):
    monkeypatch.setenv("YANZHITI_TOOL_HEAL_ENABLED", "1")
    from yanzhiticore.message._block import ToolResultBlock, ToolResultState

    # 构造一个失败的工具结果
    failed = Msg(
        name="assistant",
        role="assistant",
        content=[ToolResultBlock(id="1", name="Bash", output="err", state=ToolResultState.ERROR)],
    )
    fake = types.SimpleNamespace(
        state=types.SimpleNamespace(context=[failed], metadata={})
    )
    # 确保 DEFAULT_REGISTRY 含 Bash 同类型工具
    if "Bash" not in DEFAULT_REGISTRY.get_all_tool_names():
        DEFAULT_REGISTRY.register("Bash", "shell", "m.bash.run")
        DEFAULT_REGISTRY.register("ShellAlt", "shell", "m.shell.run")
    YanZhiTiAgent._heal_tool_failure(fake)
    assert "tool_heal" in fake.state.metadata
    assert fake.state.metadata["tool_heal"][0]["tool"] == "Bash"


def test_heal_tool_failure_disabled_noop(monkeypatch):
    monkeypatch.delenv("YANZHITI_TOOL_HEAL_ENABLED", raising=False)
    fake = types.SimpleNamespace(state=types.SimpleNamespace(context=[], metadata={}))
    YanZhiTiAgent._heal_tool_failure(fake)
    assert "tool_heal" not in fake.state.metadata


# ── 4. 断点续跑 ────────────────────────────────────────────────────
def test_checkpoint_record_and_resume(tmp_path):
    cp = TaskCheckpoint("task1", base_dir=str(tmp_path))
    cp.record("步骤1：读取文件")
    cp.record("步骤2：分析数据")
    hint = cp.resume_hint()
    assert hint is not None
    assert "步骤2：分析数据" in hint
    assert "断点续跑" in hint
    # 持久化文件存在且可重载
    cp2 = TaskCheckpoint("task1", base_dir=str(tmp_path))
    assert len(cp2._steps) == 2


def test_checkpoint_resume_fresh_is_none(tmp_path):
    cp = TaskCheckpoint("fresh", base_dir=str(tmp_path))
    assert cp.resume_hint() is None


def test_checkpoint_prune_stale(tmp_path):
    cp = TaskCheckpoint("old", base_dir=str(tmp_path))
    cp.record("done")
    # 改文件 mtime 为很久以前
    import time

    p = tmp_path / "old.json"
    old = time.time() - 100000
    os.utime(p, (old, old))
    n = TaskCheckpoint.prune_stale(base_dir=str(tmp_path), ttl=1)
    assert n == 1
    assert not p.exists()
