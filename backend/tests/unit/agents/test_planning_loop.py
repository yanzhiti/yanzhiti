# -*- coding: utf-8 -*-
"""PlanningLoop 端到端测试：验证 Spec→Design→Tasks 三阶段串联、落盘与 Review Gate。"""
import asyncio
import os
import tempfile
from pathlib import Path

import pytest

from yanzhiti.agents.loops import PlanningLoop
from yanzhiti.agents.loops.framework import LoopContext
from yanzhiti.agents.loops.planning import (
    as_coding_context,
    load_template,
    run_full_planning,
)


async def _dummy_executor(instruction, ctx):
    """模拟 StepExecutor：返回 prompt 长度作为"生成的文档"。"""
    return (True, f"[doc from prompt len={len(instruction)}]")


@pytest.fixture
def loop():
    ctx = LoopContext.new("test-ws", max_iterations=3)
    return PlanningLoop(ctx, _dummy_executor)


@pytest.mark.asyncio
async def test_planning_runs_three_phases(loop):
    res = await loop.run("用户想要一个 Provider 配置弹窗")
    assert res.success is True
    assert res.iterations == 3
    assert "SPEC" in res.summary
    assert "DESIGN" in res.summary
    assert "TASKS" in res.summary
    assert res.meta["phases"] == ["spec", "design", "tasks"]
    assert all(res.meta["approved"].values())


@pytest.mark.asyncio
async def test_planning_writes_docs(loop):
    with tempfile.TemporaryDirectory() as d:
        res = await loop.run("需求", docs_dir=d)
        assert res.success
        for fn in ("spec.md", "design.md", "tasks.md"):
            p = os.path.join(d, fn)
            assert os.path.exists(p), f"{fn} 未落盘"
            assert os.path.getsize(p) > 0


@pytest.mark.asyncio
async def test_planning_writes_workspace_planning_md(loop):
    """文档即上下文闭环：三文档合并落盘为工作区 PLANNING.md。"""
    with tempfile.TemporaryDirectory() as ws:
        res = await loop.run("需求", workspace_dir=ws)
        assert res.success
        planning = os.path.join(ws, "PLANNING.md")
        assert os.path.exists(planning), "PLANNING.md 未落盘"
        text = open(planning, encoding="utf-8").read()
        assert "## SPEC" in text and "## DESIGN" in text and "## TASKS" in text
        assert res.meta["planning_doc"] == planning


def test_read_planning_doc():
    from yanzhiti.agents.loops.planning import read_planning_doc, write_planning_doc
    from yanzhiti.agents.loops.planning import PlanningResult

    with tempfile.TemporaryDirectory() as ws:
        r = PlanningResult(spec="S", design="D", tasks="T")
        path = write_planning_doc(ws, r)
        assert path.endswith("PLANNING.md")
        assert read_planning_doc(ws) is not None
        assert read_planning_doc("/nonexistent/path") is None


def test_prompt_injects_planning_doc():
    """Coding Agent System Prompt 自动注入工作区 PLANNING.md。"""
    from yanzhiti.agents.loops.planning import write_planning_doc, PlanningResult
    from yanzhiti.agents.prompt import build_system_prompt_from_working_dir

    with tempfile.TemporaryDirectory() as ws:
        write_planning_doc(ws, PlanningResult(spec="S", design="D", tasks="T"))
        rendered = build_system_prompt_from_working_dir(
            working_dir=Path(ws), enabled_files=[]
        )
        assert "Planning Phase" in rendered
        assert "## SPEC" in rendered


@pytest.mark.asyncio
async def test_review_gate_rejects(loop):
    def gate(phase, content):
        return phase != "design"  # design 阶段被拒

    res = await loop.run("需求", review_gate=gate)
    assert res.success is False
    assert res.meta["failed_phase"] == "design"
    assert res.meta["rejected"] is True


def test_loop_planning_registered():
    """loop_planning 工具已注册到 loops tools 模块。"""
    import inspect

    from yanzhiti.agents.loops import tools as loop_tools

    assert hasattr(loop_tools, "loop_planning")
    assert inspect.iscoroutinefunction(loop_tools.loop_planning)


def test_planning_module_standalone():
    """不依赖 Loop 框架，直接验证 planning 模块全流程。"""

    def fake_llm(prompt):
        return f"[x len={len(prompt)}]"

    with tempfile.TemporaryDirectory() as d:
        res = run_full_planning(fake_llm, docs_dir=d)
        assert res.spec and res.design and res.tasks
        ctx = as_coding_context(res)
        assert "SPEC" in ctx and "DESIGN" in ctx and "TASKS" in ctx


def test_templates_present():
    for t in ("spec_template.md", "design_template.md", "tasks_template.md"):
        assert load_template(t).strip(), f"{t} 为空"
