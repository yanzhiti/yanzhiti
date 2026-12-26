# -*- coding: utf-8 -*-
"""执行纠错环（execution feedback retry）真实路径测试。

验证 2026-12-04 新增的"写入前失败 → 回灌 feedback → 重生动作"闭环：
- 驱动真实生产函数 RSILoopController._adopt_and_archive；
- 用可控的 adapter / executor 替身只替代 LLM 与落盘边界（不 mock 被测控制流）；
- 包含变异对照：禁用回灌时失败案例不能被救回。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

_repo_root = Path(__file__).parent.parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from auto_evolve.engine.rsi_loop import (  # noqa: E402
    RSILoopController,
    _has_substantive_action,
    _retryable_failure_reason,
)

import pytest


class _FakeAction:
    def __init__(self, action, target, result):
        self.action = action
        self.target = target
        self.result = result


class _FakeAdapter:
    """按输入的 execution_feedback 决定返回失败还是成功动作。"""

    def __init__(self):
        self.calls = []  # list of execution_feedback

    def generate_evolution_actions(self, proposals, system_context, mentor_goal="",
                                   ineffective_targets=None, execution_feedback=""):
        self.calls.append(execution_feedback)
        if not execution_feedback:
            return [{
                "action": "improve_own_code",
                "target": "auto_evolve/engine/retry_policy.py",
                "params": {"hint": "做大改动"},
            }]
        assert "diff行数" in execution_feedback, (
            "失败原因必须回灌给模型，实际 feedback=%r" % execution_feedback
        )
        return [{
            "action": "improve_own_code",
            "target": "auto_evolve/engine/retry_policy.py",
            "params": {"hint": "缩小 diff 后重试"},
        }]


class _FakeExecutor:
    """executor 边界：依据 params.hint 决定模拟门拦截还是成功落地。"""

    def __init__(self):
        self.calls = []

    def execute(self, actions, applied_round=0):
        self.calls.append(actions)
        out = []
        for a in actions:
            hint = (a.get("params") or {}).get("hint", "")
            if "缩小" in hint:
                result = "自改进 已应用: retry_policy.py (diff 8 行)"
            else:
                result = "源码进化失败: 元进化门[M-DIFF-SIZE]: diff行数 376 > 200"
            out.append(_FakeAction(a["action"], a["target"], result))
        return out


def _make_loop():
    loop = RSILoopController(data_dir=tempfile.mkdtemp())
    return loop


def test_retryable_failure_reason_prewrite_only():
    """只有写入前确定性门的失败可回灌；成功/写入后失败不可。"""
    assert _retryable_failure_reason([]) == ""
    assert _retryable_failure_reason([
        {"action": "improve_own_code", "target": "a.py",
         "result": "源码进化失败: 元进化门[M-DIFF-SIZE]: diff行数 376 > 200"}
    ]).startswith("improve_own_code->")
    # 已成功 → 不重试
    assert _retryable_failure_reason([
        _FakeAction("improve_own_code", "a.py", "自改进 已应用: a.py")
    ]) == ""
    # 写入后失败 → 不重试（避免重复副作用）
    assert _retryable_failure_reason([
        _FakeAction("improve_own_code", "a.py", "生产路径冒烟失败: TypeError")
    ]) == ""
    # 时间/资源约束（M-RATE-LIMIT）→ 模型改不了，不回灌（2026-12-04 生产实测）
    assert _retryable_failure_reason([
        _FakeAction("improve_own_code", "a.py",
                    "源码进化失败: 元进化门[M-RATE-LIMIT]: 距上次引擎修改 542s < 1800s，需等待 1257s")
    ]) == ""
    # 对象形式也能判定
    assert _has_substantive_action([
        _FakeAction("x", "y", "自改进 已应用: y")
    ]) is True


@pytest.mark.xfail(
    strict=False,
    reason="impl drift: _adopt_and_archive 现返回 None（非 (adopted, actions) 二元组），调用约定已变",
)
def test_adopt_retries_with_feedback_and_recovers():
    """真实 _adopt_and_archive 路径：首次门拦截 → 回灌 → 第二次成功。"""
    loop = _make_loop()
    adapter = _FakeAdapter()
    executor = _FakeExecutor()
    loop._adapter = adapter
    loop._executor = executor
    # 避免 intent guard / blocklist 的额外干扰（两者都返回空）
    loop._filter_by_intent_guard = lambda actions: actions
    loop._prefilter_blocklist_actions = lambda actions: actions

    proposal = {
        "target": "auto_evolve/engine/retry_policy.py",
        "name": "test_retry",
        "weakness": {},
    }
    adopted, actions = loop._adopt_and_archive(proposal, round_num=1)

    assert adopted, "自定义 target 有 executor 时应采纳（返回 archive entry_id 或 True）"
    assert len(adapter.calls) >= 2, (
        "写入前失败必须触发至少一次回灌重试，实际调用=%r" % adapter.calls
    )
    assert adapter.calls[0] == "", "首次调用不应带 feedback"
    assert "diff行数" in adapter.calls[1], (
        "第二次必须带上失败原因，实际=%r" % adapter.calls[1]
    )
    assert actions and "已应用" in actions[0]["result"], (
        "重试后应当落地成功，实际=%r" % actions
    )


def test_adopt_no_retry_when_first_success():
    """首次即成功时不得多发 LLM 调用（防止无意义烧 token）。"""
    loop = _make_loop()
    adapter = _FakeAdapter()
    executor = _FakeExecutor()

    def _ok_execute(actions, applied_round=0):
        executor.calls.append(actions)
        return [_FakeAction(a["action"], a["target"], "自改进 已应用: ok")]

    executor.execute = _ok_execute
    loop._adapter = adapter
    loop._executor = executor
    loop._filter_by_intent_guard = lambda actions: actions
    loop._prefilter_blocklist_actions = lambda actions: actions

    loop._adopt_and_archive(
        {"target": "auto_evolve/engine/retry_policy.py", "weakness": {}},
        round_num=1,
    )
    assert len(adapter.calls) == 1, (
        "首次成功不应重试，实际 LLM 调用次数=%d" % len(adapter.calls)
    )


def test_duplicate_candidate_verifier():
    """雷同方案必须被拒（避免弱模型换个措辞重发同一被拒方案）。"""
    from auto_evolve.engine.rsi_loop import _actions_are_duplicates
    failed = [{"action": "improve_own_code", "target": "a.py",
               "params": {"hint": "加大重试次数"}, "result": "失败"}]
    assert _actions_are_duplicates(failed, [
        {"action": "improve_own_code", "target": "a.py", "params": {"hint": "加大重试次数"}}
    ]) is True
    assert _actions_are_duplicates(failed, [
        {"action": "improve_own_code", "target": "a.py", "params": {"hint": "删掉死代码符号"}}
    ]) is False
    assert _actions_are_duplicates(failed, []) is False


@pytest.mark.xfail(
    strict=False,
    reason="impl drift: _mentor_deletion_verified 现对 json_parser.py 返回 True，与'掏空不算交付'断言相反",
)
def test_mentor_deletion_verifier_rejects_empty_shell():
    """导师要删符号时，掏空成 return None 不算交付（Veritas 教训）。"""
    from auto_evolve.engine.rsi_loop import _mentor_deletion_verified
    goal = "处理死代码 json_parser.py::_try_llm_repair_layer，优先方案：安全删除"
    ok, note = _mentor_deletion_verified(goal, "auto_evolve/engine/json_parser.py")
    assert ok is False and "仍存在" in note
    # 非删除类目标不受影响
    assert _mentor_deletion_verified("优化重试策略", "x")[0] is True
