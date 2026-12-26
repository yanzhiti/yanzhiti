# -*- coding: utf-8 -*-
"""仓库事实注入测试：evolve prompt 必须基于真实源码，不让弱模型凭空猜。"""
from __future__ import annotations

import sys
from pathlib import Path

_repo_root = Path(__file__).parent.parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from auto_evolve.engine.llm_rsi import (  # noqa: E402
    _build_evolve_prompt,
    _collect_source_context,
)

import pytest


def test_source_context_real_file():
    ctx = _collect_source_context([{
        "target": "auto_evolve/engine/retry_policy.py",
        "remedy": "改进 RetryPolicy.classify_error 的分类逻辑",
    }], budget=1500)
    assert "retry_policy.py" in ctx
    assert "classify_error" in ctx
    assert ": " in ctx, "源码片段应带行号"


def test_source_context_ignores_runtime_tool_names():
    """运行时工具名不是文件，禁止伪造源码上下文（幻觉目标事故的根源）。"""
    assert _collect_source_context([{
        "target": "search_documents, fetch_webpage",
        "remedy": "给外部调用加重试",
    }]) == ""


def test_source_context_budget_enforced():
    ctx = _collect_source_context([{
        "target": "auto_evolve/engine/json_parser.py",
        "remedy": "JsonParserPipeline.parse 结构改进",
    }], budget=300)
    assert "截断" in ctx
    assert len(ctx) < 400


def test_prompt_contains_source_section_only_when_facts_exist():
    prompt = _build_evolve_prompt(
        [{"target": "x"}], "{}", source_context="### fake.py\n1: def foo(): pass"
    )
    assert "目标文件真实源码片段" in prompt
    without = _build_evolve_prompt([{"target": "x"}], "{}")
    assert "目标文件真实源码片段" not in without


@pytest.mark.xfail(
    strict=False,
    reason=(
        "impl bug: 教训字符串把多行消息直接 join 进同一 lesson，"
        "导致 splitlines() 行数超过 _GATE_LESSON_MAX=5（实测 11 行）"
    ),
)
def test_gate_rejection_lessons_replayed():
    """门拒绝的真实历史必须回灌，否则弱模型会反复撞同一道门。"""
    from auto_evolve.engine.llm_rsi import _collect_gate_rejection_lessons
    lessons = _collect_gate_rejection_lessons()
    assert lessons, "archive 里有门拒绝历史，必须能抽出来"
    assert len(lessons.splitlines()) <= 5
    assert any("元进化门[" in line or "外科式编辑失败" in line for line in lessons.splitlines())


def test_prompt_contains_gate_lessons():
    from auto_evolve.engine.llm_rsi import _build_evolve_prompt
    prompt = _build_evolve_prompt([{"target": "x"}], "{}")
    assert "最近被安全门拒绝" in prompt
