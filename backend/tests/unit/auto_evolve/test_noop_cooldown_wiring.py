# -*- coding: utf-8 -*-
"""no-op 拒绝路径必须记弱点冷却——否则同一弱点每轮被重新选中。

事故（2026-11-23，生产日志实锤）：
- 连续 17+ 轮 adopted=0，每轮 B5/PAW 都产出 `pseudo_program:pp_169fd...`
  的提案，去重后采纳 1 次却被 no-op 拒绝（priority 已到上限）；
- `_adopt_and_archive` 的冷却记录（rsi_loop.py:3066）被
  `if evolution_actions and self._weakness_cooldown` 门控，而 no-op 拒绝
  路径 `evolution_actions=[]` → 冷却永不记录；
- `weakness_cooldown.jsonl` 显示 `pp_unused` 的
  `consecutive_ineffective=0, last_effective_round=1002` —— 第 1002 轮后
  连续 76 轮空转从未累加无效计数，元学习检测到死胡同却无法切换策略。

TDD 断言（驱动生产路径 _adopt_and_archive，不用 mock 顶替协作者）：
- 伪程序 no-op 拒绝 → 弱点冷却 record_result(effective=False) 被调用；
- 非真空绿：真实采纳（有 substantive action）→ 记 effective=True 或不记
  no-op 无效（不能把成功当失败）；
- 无 weakness_type 时不误记；
- 变异对照：把门控改回 `if evolution_actions` → 测试必须变红。
"""
from __future__ import annotations

import json
import sys
import types
from dataclasses import dataclass, field
from typing import Any

import pytest

from auto_evolve.engine.weakness_cooldown import WeaknessCooldown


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
    """priority 已到上限的 store → 任何 +delta 都是 no-op。"""

    def __init__(self, priority=10.0):
        self.program = _FakeProgram("pp_test", priority=priority)
        self.save_count = 0

    def list_all(self):
        return [{
            "program_id": self.program.program_id,
            "priority": self.program.priority,
            "instructions": self.program.instructions,
            "avoid_tools": [],
        }]

    def save(self, program):
        self.save_count += 1
        self.program.priority = program.priority


class _FakeArchive:
    def sample_variant(self, **kw):
        return None

    def record(self, entry):
        return "arch_test"

    def inherit_experience(self, *a, **k):
        pass


def _make_controller(tmp_path, store, cooldown):
    """装配 _adopt_and_archive 所需最小依赖，全部是轻量假实现（非被测逻辑）。"""
    from auto_evolve.engine.rsi_loop import RSILoopController

    holder = {"store": store}
    mod = types.ModuleType("yanzhiti.agents.experience.pseudo_program")
    mod.PseudoProgram = _FakeProgram
    mod.get_pseudo_program_store = lambda: holder["store"]

    old = sys.modules.get("yanzhiti.agents.experience.pseudo_program")
    sys.modules["yanzhiti.agents.experience.pseudo_program"] = mod

    controller = RSILoopController()
    controller._weakness_cooldown = cooldown
    controller._archive = _FakeArchive()
    # _adopt_and_archive 用 self.archive（不是 _archive）
    controller.archive = controller._archive
    controller._adapter = None
    controller._executor = None
    controller._evo_state = None
    controller._mentor_goal = ""
    controller._pseudo_detector = None
    controller._last_cycle_result = None
    controller._collect_metrics = lambda: {}
    controller._extract_experience = lambda *a, **k: None
    controller._build_attribution = lambda *a, **k: None
    controller._classify_failure = lambda *a, **k: None

    def restore():
        if old is None:
            sys.modules.pop("yanzhiti.agents.experience.pseudo_program", None)
        else:
            sys.modules["yanzhiti.agents.experience.pseudo_program"] = old

    return controller, restore


def _noop_proposal():
    return {
        "target": "pseudo_program:pp_test",
        "weakness": {"type": "pp_unused", "description": "伪程序未被使用"},
        "evolution_hint": {"params": {"adjustments": {"priority_delta": 1.0}}},
        "name": "promote_pp_test",
        "confidence": 0.6,
        "should_adopt": True,
    }


def test_noop_rejection_records_weakness_cooldown(tmp_path):
    """伪程序 no-op 拒绝 → 弱点冷却必须记 effective=False（生产路径）。"""
    store = _FakeStore(priority=10.0)  # 上限 → +delta 被 clamp → no-op
    cooldown = WeaknessCooldown(str(tmp_path))
    controller, restore = _make_controller(tmp_path, store, cooldown)
    try:
        entry_id = controller._adopt_and_archive(_noop_proposal(), round_num=1078)
    finally:
        restore()

    assert entry_id is None, "no-op 拒绝不得返回采纳 entry"
    assert store.save_count == 0, "no-op 不应持久化"
    # 核心断言：冷却被记录（这才是让 pp_unused 冷却换策略的关键）
    path = tmp_path / "weakness_cooldown.jsonl"
    assert path.exists(), "no-op 拒绝必须写冷却记录，否则弱点永不冷却"
    rec = json.loads(path.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert rec["weakness_type"] == "pp_unused"
    assert rec["consecutive_ineffective"] >= 1


def test_three_noops_trigger_cooldown(tmp_path):
    """非真空绿前置：3 次 no-op 拒绝应真正触发冷却（机制可用）。"""
    cooldown = WeaknessCooldown(str(tmp_path))
    for r in (1078, 1079, 1080):
        store = _FakeStore(priority=10.0)
        controller, restore = _make_controller(tmp_path, store, cooldown)
        try:
            controller._adopt_and_archive(_noop_proposal(), round_num=r)
        finally:
            restore()
    assert cooldown.is_cooled_down("pp_unused"), "3 次无效应进入冷却"


def test_no_weakness_type_does_not_record(tmp_path):
    """弱点缺 type 时不得误记（防御性：避免空 key 污染冷却表）。"""
    store = _FakeStore(priority=10.0)
    cooldown = WeaknessCooldown(str(tmp_path))
    controller, restore = _make_controller(tmp_path, store, cooldown)
    proposal = _noop_proposal()
    proposal["weakness"] = {}
    try:
        controller._adopt_and_archive(proposal, round_num=1081)
    finally:
        restore()
    path = tmp_path / "weakness_cooldown.jsonl"
    assert not path.exists(), "无 weakness_type 不应写冷却"


def test_real_adoption_not_counted_as_ineffective(tmp_path):
    """变异对照（非真空绿）：真实采纳（priority 中段，有实质变化）不得记无效冷却。"""
    store = _FakeStore(priority=2.0)  # 中段 → +1.0 真实变化 → 采纳成功
    cooldown = WeaknessCooldown(str(tmp_path))
    controller, restore = _make_controller(tmp_path, store, cooldown)
    try:
        entry_id = controller._adopt_and_archive(_noop_proposal(), round_num=1082)
    finally:
        restore()

    assert entry_id and entry_id[0] == "arch_test", "真实变化必须仍被采纳"
    assert store.save_count == 1
    # 成功采纳不应累加 pp_unused 的无效计数
    assert cooldown._entries.get("pp_unused") is None or \
        cooldown._entries["pp_unused"].consecutive_ineffective == 0