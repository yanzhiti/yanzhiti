"""阶段 2.3 / 2.4：策略升级与差异性要求的回归测试。

背景（2026-12-07 实测事故）：
导师目标「真删除 ``json_parser.py::_try_llm_repair_layer``」被**同一招数**
（掏空方法体）重复尝试 **104 次**、跨 3 天。每次措辞都不同（所以语义
判重一度也拦不住），但**动作类别与目标完全相同** —— 这是唯一稳定的
判别维度。

本文件锁定：
  1. ``_should_drop_for_repetition``：连续失败达阈值 → 丢弃候选；
  2. 换策略类别 → 不丢弃（不能把路全堵死）；
  3. ``_repetition_hint``：把"已试过什么、失败在什么类别"告诉 LLM；
  4. 端到端：连续记账 3 次后，真实 ``_propose`` 路径丢弃同策略候选。

⚠️ 变异对照记录（2026-12-07 实测）：
  把 ``_should_drop_for_repetition`` 恒返回 False 后，
  ``test_propose_drops_repeated_strategy`` 会变红。
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))

from auto_evolve.engine.failure_ledger import FailureLedger  # noqa: E402


TARGET = "auto_evolve/engine/json_parser.py"
REASON = "掏空/假删除检查失败: 符号 _try_llm_repair_layer 被掏空"


def _ledger_with_failures(tmp_path, count: int, action: str = "improve_own_code"):
    """造一个已记账 N 次失败的账本。"""
    ledger = FailureLedger(str(tmp_path))
    for _ in range(count):
        ledger.record(target=TARGET, action=action, reason=REASON)
    return ledger


def _make_loop(tmp_path):
    """造一个最小可用的 RSILoopController（不连 LLM）。"""
    from auto_evolve.engine.rsi_loop import RSILoopController
    loop = RSILoopController.__new__(RSILoopController)
    loop._failure_ledger = _ledger_with_failures(tmp_path, 3)
    loop._adapter = None
    return loop


class TestShouldDropForRepetition:
    """核心闸门：连续失败达阈值 → 丢弃。"""

    def test_drops_after_threshold(self, tmp_path):
        loop = _make_loop(tmp_path)
        assert loop._should_drop_for_repetition("improve_own_code", TARGET) is True

    def test_does_not_drop_below_threshold(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 2)
        assert lp._should_drop_for_repetition("improve_own_code", TARGET) is False

    def test_different_strategy_not_dropped(self, tmp_path):
        """换策略类别 → 不丢弃。"""
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 5)
        # 失败的策略是 agent_code_edit（improve_own_code），
        # 外科式修改（modify_source_diff）是另一条路 → 必须放行
        assert lp._should_drop_for_repetition("modify_source_diff", TARGET) is False

    def test_different_target_not_dropped(self, tmp_path):
        """不同目标不受牵连。"""
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 5)
        assert lp._should_drop_for_repetition(
            "improve_own_code", "other/file.py") is False

    def test_no_ledger_is_safe(self, tmp_path):
        """账本缺失时不得崩（放行）。"""
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = None
        assert lp._should_drop_for_repetition("improve_own_code", TARGET) is False


class TestRepetitionHint:
    """提示注入：把"已试过什么"告诉 LLM。"""

    def test_hint_mentions_failed_strategies(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 3)
        hint = lp._repetition_hint(TARGET)
        assert hint, "有失败历史时必须生成提示"
        assert TARGET in hint
        assert "失败" in hint
        assert "换" in hint or "不得重复" in hint

    def test_hint_empty_without_failures(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = FailureLedger(str(tmp_path))
        assert lp._repetition_hint(TARGET) == ""

    def test_hint_safe_without_ledger(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController as L
        lp = L.__new__(L)
        lp._failure_ledger = None
        assert lp._repetition_hint(TARGET) == ""


class TestProposeDropsRepeatedStrategy:
    """端到端：真实 ``_propose`` 路径丢弃同策略候选。

    走的是 ``_propose`` 本身（生产路径），用假 adapter 提供 LLM 提案 ——
    假的是**外部 LLM 协作者**（生产里也是外部模型），但被测的过滤逻辑
    是真代码。
    """

    def test_propose_drops_repeated_strategy(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController as L

        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 3)
        lp._evo_state = None
        lp._meta_learning = None
        lp._world_model = None
        lp._mentor_goal = ""
        lp._current_direction = lambda: "generic"

        class _FakeAdapter:
            def __init__(self):
                self.calls = 0

            def propose(self, weaknesses):
                self.calls += 1
                return [{
                    "name": "fix_json_parser",
                    "action": "improve_own_code",
                    "target": TARGET,
                    "remedy": "彻底删除 _try_llm_repair_layer 的实现",
                    "confidence": 0.9,
                }]

        adapter = _FakeAdapter()
        lp._adapter = adapter

        # archive 判重：给一个空 archive，避免"与历史重复"先把它滤掉
        class _EmptyArchive:
            def is_duplicate(self, remedy, threshold=0.7, target=""):
                return False

            def find_conflicting_proposals(self, *a, **k):
                return []

        lp.archive = _EmptyArchive()

        proposals = lp._propose([{
            "type": "tool_repeated_failure",
            "tool": "parse_json",
            "target": TARGET,
        }])

        assert proposals == [], (
            f"连续失败 3 次的同策略候选未被丢弃：{proposals}"
        )
        assert adapter.calls == 1, "仍应调用过一次 LLM（丢弃发生在过滤阶段）"

    def test_propose_keeps_different_strategy(self, tmp_path):
        """换策略类别的候选必须被保留（不能把路全堵死）。"""
        from auto_evolve.engine.rsi_loop import RSILoopController as L

        lp = L.__new__(L)
        lp._failure_ledger = _ledger_with_failures(tmp_path, 3)
        lp._evo_state = None
        lp._meta_learning = None
        lp._world_model = None
        lp._mentor_goal = ""
        lp._current_direction = lambda: "generic"

        class _FakeAdapter:
            def propose(self, weaknesses):
                return [{
                    "name": "surgical_delete",
                    "action": "modify_source_diff",
                    "target": TARGET,
                    "remedy": "用外科式 diff 精确移除 def 行与方法体",
                    "confidence": 0.9,
                }]

        class _EmptyArchive:
            def is_duplicate(self, remedy, threshold=0.7, target=""):
                return False

            def find_conflicting_proposals(self, *a, **k):
                return []

        lp._adapter = _FakeAdapter()
        lp.archive = _EmptyArchive()

        proposals = lp._propose([{
            "type": "tool_repeated_failure",
            "tool": "parse_json",
            "target": TARGET,
        }])
        assert len(proposals) == 1, (
            f"不同策略的候选被误杀：{proposals}"
        )
        assert proposals[0]["action"] == "modify_source_diff"
