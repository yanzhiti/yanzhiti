# -*- coding: utf-8 -*-
"""集成测试：CustomerAgent.fire_law / recall 真实触发 + api 接入函数。"""
from __future__ import annotations

import asyncio

from yanzhiti.agents.customer_agent import CustomerAgent, CustomerAgentConfig
from yanzhiti.app.chats import api as chats_api
from yanzhiti.app.chats.session import SafeJSONSession


class _FakeGene:
    def __init__(self):
        self.fired = []
    def fire(self, event, tool, ok):
        self.fired.append((event, tool, ok))


class _FakeMemory:
    def __init__(self, hits):
        self._hits = hits
    async def search_combined(self, query, top_k=5):
        return self._hits


def _make_ca(gene=None, memory=None):
    ca = CustomerAgent(CustomerAgentConfig(customer_id="u1", working_dir="/tmp/ca"))
    if gene is not None:
        ca._gene = gene
    if memory is not None:
        ca._memory = memory
    return ca


def test_fire_law_triggers_customer_gene():
    """fire_law 成功/失败都触发客户 GeneRuntime.fire（on_success/on_error）。"""
    g = _FakeGene()
    ca = _make_ca(gene=g)
    ca.fire_law("loan_calc", ok=True)
    ca.fire_law("credit_check", ok=False)
    assert ("on_success", "loan_calc", True) in g.fired
    assert ("on_error", "credit_check", False) in g.fired


def test_fire_law_no_gene_does_not_raise():
    """无 GeneRuntime 时 fire_law 静默不抛（且尝试平台级 bridge 聚合）。"""
    ca = _make_ca(gene=None)
    ca.fire_law("x", ok=True)  # 不应抛


def test_recall_returns_memory_hits():
    """recall 从记忆后端取回片段。"""
    m = _FakeMemory([{"text": "客户去年 refinance 过车贷"}])
    ca = _make_ca(memory=m)
    hits = asyncio.run(ca.recall("车贷历史"))
    assert hits == [{"text": "客户去年 refinance 过车贷"}]


def test_recall_no_memory_returns_empty():
    ca = _make_ca(memory=None)
    assert asyncio.run(ca.recall("x")) == []


def test_notify_tool_outcome_delegates():
    """notify_tool_outcome 把工具结果转发给 session.customer_agent.fire_law。"""
    g = _FakeGene()
    ca = _make_ca(gene=g)
    sess = SafeJSONSession(save_dir="/tmp/sess")
    sess.customer_agent = ca
    chats_api.notify_tool_outcome(sess, "shell", ok=True)
    assert ("on_success", "shell", True) in g.fired


def test_notify_tool_outcome_no_agent_is_noop():
    """无 customer_agent 的 session 调用 notify 不抛。"""
    sess = SafeJSONSession(save_dir="/tmp/sess")
    sess.customer_agent = None
    chats_api.notify_tool_outcome(sess, "shell", ok=True)


def test_build_customer_context_injects_recall():
    """build_customer_context 把 recall 结果拼成文本。"""
    m = _FakeMemory([{"text": "preferred contact: email"}])
    ca = _make_ca(memory=m)
    sess = SafeJSONSession(save_dir="/tmp/sess")
    sess.customer_agent = ca
    ctx = asyncio.run(chats_api.build_customer_context(sess, "联系方式"))
    assert "preferred contact: email" in ctx


def test_build_customer_context_no_agent_empty():
    sess = SafeJSONSession(save_dir="/tmp/sess")
    sess.customer_agent = None
    assert asyncio.run(chats_api.build_customer_context(sess, "x")) == ""
