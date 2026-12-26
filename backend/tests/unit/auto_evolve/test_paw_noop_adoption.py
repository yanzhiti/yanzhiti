# -*- coding: utf-8 -*-
"""伪程序空转采纳回归：priority 到上限/无需变更不得记为成功采纳。

事故（2026-11-23）：真实运行 50/50 采纳是 promote_pp +1.0 priority，
``metrics_before == metrics_after``，无限循环而非真实成长。根因两处：
1. ``_apply_pseudo_program_optimization`` 第 3749 行把 clamp 后无变化的
   ``priority: 10.0 → 10.0`` 也 append 进 changes；
2. 第 3786 行 ``无需变更 ... return True  # 仍视为采纳成功`` —— 明确把 no-op
   判为成功。

TDD 断言：
- priority 已在上限、delta=+1 → 必须 return False（不是采纳）；
- priority 在中段、delta=+1 → 真实变化 → return True（非真空绿）；
- 无任何 adjustment → return False；
- 变异对照：真有 on_error 更新时仍 return True。

对照社区结论（Darwin- Gödel Machine / self-improvement-loops）：
"A broken improver that silently returns its input unchanged looks like
 stability in aggregate metrics. Track edit diffs, not only scores."
"""
from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from typing import Any

import pytest


@dataclass
class _FakeProgram:
    program_id: str
    priority: float = 2.0
    instructions: list = field(default_factory=list)
    avoid_tools: list = field(default_factory=list)

    @classmethod
    def from_dict(cls, d):
        return cls(
            program_id=d["program_id"],
            priority=d.get("priority", 2.0),
            instructions=d.get("instructions", []),
            avoid_tools=list(d.get("avoid_tools", [])),
        )


class _FakeStore:
    def __init__(self, program: _FakeProgram):
        self.program = program
        self.save_count = 0

    def list_all(self):
        return [{
            "program_id": self.program.program_id,
            "priority": self.program.priority,
            "instructions": self.program.instructions,
            "avoid_tools": list(self.program.avoid_tools),
        }]

    def save(self, program):
        self.save_count += 1
        self.program.priority = program.priority
        self.program.instructions = program.instructions
        self.program.avoid_tools = program.avoid_tools


@pytest.fixture
def pp_env(monkeypatch):
    """把 pseudo_program 模块替换为可控假实现，隔离掉真实 store I/O。"""
    from auto_evolve.engine.rsi_loop import RSILoopController

    holder: dict[str, Any] = {"store": None}

    mod = types.ModuleType("yanzhiti.agents.experience.pseudo_program")
    mod.PseudoProgram = _FakeProgram
    mod.get_pseudo_program_store = lambda: holder["store"]

    monkeypatch.setitem(sys.modules, "yanzhiti.agents.experience.pseudo_program", mod)
    # 绕过重量级构造，只装配被测试方法需要的依赖（无）。
    controller = object.__new__(RSILoopController)
    return controller, holder


def _set_program(holder, priority=2.0, **kwargs):
    holder["store"] = _FakeStore(_FakeProgram("pp_test", priority=priority, **kwargs))
    return holder["store"]


def test_priority_at_ceiling_delta_is_noop_not_adopted(pp_env):
    """priority 已到 10.0，+1.0 被 clamp 掉 → 无实质变化 → 不得采纳。"""
    controller, holder = pp_env
    store = _set_program(holder, priority=10.0)
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {"priority_delta": 1.0}}}
    )
    assert ok is False, "clamp 无变化时不得记为采纳成功"
    assert store.save_count == 0, "无变化不应触发持久化（避免假绿 churn）"


def test_priority_at_floor_negative_delta_is_noop_not_adopted(pp_env):
    """priority 已到下限 0.1，-1.0 被 clamp 掉 → 不得采纳。"""
    controller, holder = pp_env
    store = _set_program(holder, priority=0.1)
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {"priority_delta": -1.0}}}
    )
    assert ok is False
    assert store.save_count == 0


def test_no_adjustments_is_noop_not_adopted(pp_env):
    """空 adjustments → 无任何变更 → 不得采纳。"""
    controller, holder = pp_env
    store = _set_program(holder, priority=2.0)
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {}}}
    )
    assert ok is False
    assert store.save_count == 0


def test_real_priority_change_is_still_adopted(pp_env):
    """非真空绿：中段 priority +1.0 是真实变化，必须仍返回 True。"""
    controller, holder = pp_env
    store = _set_program(holder, priority=2.0)
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {"priority_delta": 1.0}}}
    )
    assert ok is True
    assert store.save_count == 1
    assert store.program.priority == 3.0


def test_real_on_error_change_is_still_adopted(pp_env):
    """变异对照：on_error 策略真更新时必须仍返回 True。"""
    controller, holder = pp_env

    @dataclass
    class _Inst:
        on_error: str = "skip"

    store = _set_program(holder, priority=2.0, instructions=[_Inst("skip"), _Inst("skip")])
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {"on_error_strategy": "retry"}}}
    )
    assert ok is True
    assert store.save_count == 1


def test_set_to_same_value_is_noop_not_adopted(pp_env):
    """priority_set 到当前值 → 无变化 → 不得采纳。"""
    controller, holder = pp_env
    store = _set_program(holder, priority=5.0)
    ok = controller._apply_pseudo_program_optimization(
        "pp_test", {"params": {"adjustments": {"priority_set": 5.0}}}
    )
    assert ok is False
    assert store.save_count == 0


def test_builtin_target_correction_keeps_false():
    """采纳修正不得把内置 target 的 False 翻回 True。

    保护修复链：_apply_pseudo_program_optimization 返回 False 后，
    _corrected_adopted_value 必须保持 False（否则 no-op 拦截被绕过）。
    """
    from auto_evolve.engine.rsi_loop import _corrected_adopted_value

    corrected, reason = _corrected_adopted_value(
        adopted=False, builtin_adopted=True, evolution_actions=[]
    )
    assert corrected is False
    assert reason == ""
