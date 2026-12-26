# -*- coding: utf-8 -*-
"""Tests for TeamOrchestrationBridge（原则 #5 精简工作流门面）."""
from __future__ import annotations

import asyncio

from yanzhiti.gene.bridge_xingzierai import TeamOrchestrationBridge


def test_degrade_without_manager():
    """无 manager 时 orchestrate 降级返回空 dict（single-agent 信号）。"""
    b = TeamOrchestrationBridge()
    out = asyncio.run(b.orchestrate(goal="x"))
    assert out == {}


def test_degrade_without_router():
    """无 router 时 select_paradigm 默认 (ar, OpenAI)。"""
    b = TeamOrchestrationBridge()
    assert b.select_paradigm(prompt_text="hello") == ("ar", "OpenAI")


def test_orchestrate_delegates_to_manager():
    """orchestrate 应把 goal 委托给 manager.spawn_sparse_team 并回传结果。"""
    class _FakeManager:
        async def spawn_sparse_team(self, text):
            return {"agent_a": True, "agent_b": False}

    b = TeamOrchestrationBridge(manager=_FakeManager())
    out = asyncio.run(b.orchestrate(goal="refinance car loan", tools=["loan_calc"]))
    assert out == {"agent_a": True, "agent_b": False}


def test_orchestrate_manager_exception_degrades():
    """manager 抛异常时静默降级为空 dict，不向上传播。"""
    class _BoomManager:
        async def spawn_sparse_team(self, text):
            raise RuntimeError("pg down")

    b = TeamOrchestrationBridge(manager=_BoomManager())
    out = asyncio.run(b.orchestrate(goal="x"))
    assert out == {}


def test_select_paradigm_delegates_to_router():
    """select_paradigm 应委托 router.select 并归一化 paradigm 为字符串。"""
    class _FakeRouter:
        def select(self, **kwargs):
            return ("diffusion", "Diffusion")
        def record_outcome(self, provider, *, success):
            pass

    b = TeamOrchestrationBridge(paradigm_router=_FakeRouter())
    p, prov = b.select_paradigm(prompt_text="x" * 70000)
    assert p == "diffusion"
    assert prov == "Diffusion"


def test_select_paradigm_router_exception_degrades():
    """router 抛异常时静默降级为 (ar, OpenAI)。"""
    class _BoomRouter:
        def select(self, **kwargs):
            raise RuntimeError("boom")

    b = TeamOrchestrationBridge(paradigm_router=_BoomRouter())
    assert b.select_paradigm(prompt_text="x") == ("ar", "OpenAI")


def test_record_outcome_safe():
    """record_outcome 在 router 缺失/异常时不抛。"""
    b = TeamOrchestrationBridge()
    b.record_outcome("OpenAI", success=True)  # 无 router，静默 no-op

    class _BoomRouter:
        def record_outcome(self, provider, *, success):
            raise RuntimeError("boom")

    b2 = TeamOrchestrationBridge(paradigm_router=_BoomRouter())
    b2.record_outcome("OpenAI", success=False)  # 异常静默吞
