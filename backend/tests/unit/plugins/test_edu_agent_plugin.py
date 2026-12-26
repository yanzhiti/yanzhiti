# -*- coding: utf-8 -*-
"""Edu-Agent 插件测试 —— 验证其作为 Qwen-MM 效应链终端器官的一等公民化。

覆盖：插件发现、manifest 器官声明、load/unload 可逆、以及与 Qwen-MM 的
响应式协效应闭环（上游工具失效 → 级联失效 edu_agent 器官）。
"""
import pytest

from yanzhiti.plugins.edu_agent_plugin import EduAgentPlugin, get_plugins
from yanzhiti.plugins.spacetime import SpacetimeResolver, new_context, parse_coeffects


def test_edu_agent_discovered():
    plugins = get_plugins()
    assert len(plugins) == 1
    assert plugins[0].plugin_id == "edu-agent"


def test_edu_agent_manifest_organs():
    p = EduAgentPlugin()
    assert "skill:edu_agent.cut" in p.provides_organs
    assert "skill:edu_agent.ingest" in p.provides_organs
    # requires 指向 Qwen-MM 真实工具（效应链上游）。
    assert "tool:qwenmm.video_edit.wan_t2v" in p.requires_organs
    assert "tool:qwenmm.video_memory.get_summary" in p.requires_organs
    assert "tool:qwenmm.api.vision_chat" in p.requires_organs
    assert "tool:qwenmm.search.web_search" in p.requires_organs
    assert "tool:qwenmm.read_video" in p.requires_organs


@pytest.mark.asyncio
async def test_edu_agent_load_unload_reversible():
    api = _make_api()
    p = EduAgentPlugin()
    await p.load(api)
    # load 后 ledger 至少登记了 mount 技能这条可逆效应。
    assert len(api.__spacetime__.ledger._effects) >= 1
    await p.unload(api)
    # 逆序回滚后效应清零。
    assert len(api.__spacetime__.ledger._effects) == 0


@pytest.mark.asyncio
async def test_edu_agent_coeffect_closure_with_qwenmm():
    """协效应闭环：Qwen-MM video-edit 的 wan_t2v 工具失效时，级联失效
    edu_agent.cut 器官。"""
    resolver = SpacetimeResolver()
    # edu_agent 提供 cut/ingest 器官。
    edu_spec = parse_coeffects(EduAgentPlugin.manifest.meta)
    await resolver.check_and_reserve("edu-agent", edu_spec)
    await resolver.commit("edu-agent", edu_spec)
    # qwen_mm video-edit 声明 channel: wan_t2v -> edu_agent.cut
    from yanzhiti.plugins.qwen_mm_plugins import QwenMMVideoEditPlugin

    ve = QwenMMVideoEditPlugin()
    await resolver.declare_channel("tool:qwenmm.video_edit.wan_t2v", "skill:edu_agent.cut")
    # 上游工具失效（卸载）→ 下游级联失效。
    downstream = await resolver.invalidate_downstream("tool:qwenmm.video_edit.wan_t2v")
    assert "skill:edu_agent.cut" in downstream


def _make_api():
    class FakeApi:
        def __init__(self):
            self.__spacetime__ = new_context("edu-agent")

        async def effect(self, *a, **k):
            return self.__spacetime__.effect(*a, **k)

        def log(self, *a, **k):
            pass

    return FakeApi()
