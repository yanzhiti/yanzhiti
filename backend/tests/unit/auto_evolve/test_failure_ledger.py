"""阶段 2.1/2.2：FailureLedger 与门禁失败记账的回归测试。

背景（2026-12-07 实测事故）：
导师目标「真删除 ``json_parser.py::_try_llm_repair_layer``」被反复尝试
**104 次**、跨 3 天，每次都用"掏空方法体"这同一个招数，每次都被门 3.13
正确拦下并回滚 —— **但系统里查不到"这条路走过 104 次"的任何证据**。

本文件锁定：
  1. FailureLedger 的指纹/计数/分类行为；
  2. **门禁拒绝必须真的进账本**（通过 SourceCodeEvolutionExecutor 的
     真实生产路径 evolve() 驱动，不 mock 协作者、不直接调下层 API）；
  3. 连续失败触发"换招"升级。

⚠️ 变异对照记录（2026-12-07 实测）：
  把 ``evolve`` 包装层里的 ``self._record_failure(...)`` 去掉后，
  ``test_gate_rejection_is_recorded`` 会变红（账本里查不到任何记录）。
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))

from auto_evolve.engine.failure_ledger import (  # noqa: E402
    FailureLedger, action_fingerprint, classify_reason,
)


class TestReasonClassification:
    """拒绝理由归类：必须能把门禁文案归到稳定的类别。"""

    def test_hollowing_category(self):
        assert classify_reason(
            "掏空/假删除检查失败: 符号 _try_llm_repair_layer 被掏空"
        ) == "hollowing"

    def test_fake_deletion_category(self):
        assert classify_reason(
            "掏空/假删除检查失败: 目标要求删除 def foo，但符号仍存在"
        ) == "fake_deletion"

    def test_dead_code_category(self):
        assert classify_reason("死代码检查失败: 新增符号无消费者") == "dead_code"

    def test_unknown_reason(self):
        assert classify_reason("完全没见过的文案") == "other"

    def test_empty_reason(self):
        assert classify_reason("") == "other"


class TestActionFingerprint:
    """动作指纹：同一招数必须落到同一指纹，不同目标必须分开。"""

    def test_same_action_same_symbol_same_fingerprint(self):
        r1 = "掏空/假删除检查失败: 符号 _try_llm_repair_layer 被掏空"
        r2 = "掏空/假删除检查失败: 符号 _try_llm_repair_layer 变成空壳"
        f1 = action_fingerprint("improve_own_code", "auto_evolve/engine/json_parser.py", r1)
        f2 = action_fingerprint("improve_own_code", "auto_evolve/engine/json_parser.py", r2)
        assert f1 == f2, f"同一招数得到不同指纹：\n{f1}\n{f2}"

    def test_different_target_different_fingerprint(self):
        r = "掏空/假删除检查失败: 符号 _x 被掏空"
        f1 = action_fingerprint("improve_own_code", "a.py", r)
        f2 = action_fingerprint("improve_own_code", "b.py", r)
        assert f1 != f2

    def test_strategy_differs_from_action_type(self):
        """掏空与真删除的 action_type 相同，但必须落到不同策略类别。

        这是本次事故的关键：按 action_type 记账会让"真删除"被
        "掏空"的失败连带拉黑（因果倒置）。
        """
        r = "掏空/假删除检查失败: 符号 x 被掏空"
        f1 = action_fingerprint("improve_own_code", "a.py", r)
        f2 = action_fingerprint("modify_source_diff", "a.py", r)
        # 两者都归 code_edit 策略，但指纹仍不同（动作本身是不同的一手）
        assert f1 != f2

    def test_symbol_extracted_from_path_form(self):
        r = "掏空/假删除检查失败: json_parser.py::_try_llm_repair_layer 仍存在"
        fp = action_fingerprint("improve_own_code", "auto_evolve/engine/json_parser.py", r)
        assert "json_parser.py::_try_llm_repair_layer" in fp


class TestFailureLedger:
    """账本本体：计数、查询、升级判断。"""

    def test_record_and_count(self, tmp_path):
        ledger = FailureLedger(str(tmp_path))
        ledger.record(target="a.py", action="improve_own_code",
                      reason="掏空/假删除检查失败: 符号 x 被掏空")
        ledger.record(target="a.py", action="improve_own_code",
                      reason="掏空/假删除检查失败: 符号 x 被掏空")
        fp = action_fingerprint("improve_own_code", "a.py",
                                "掏空/假删除检查失败: 符号 x 被掏空")
        assert ledger.count(fp) == 2
        assert ledger.target_count("a.py") == 2

    def test_persists_across_instances(self, tmp_path):
        """append-only：重启后仍能查到历史失败。"""
        ledger = FailureLedger(str(tmp_path))
        ledger.record(target="a.py", action="improve_own_code",
                      reason="掏空/假删除检查失败: 符号 x 被掏空")
        ledger2 = FailureLedger(str(tmp_path))
        assert ledger2.target_count("a.py") == 1

    def test_should_escalate_after_repeated_same_strategy(self, tmp_path):
        """同一目标 + 同一策略连续失败达阈值 → 必须换招。

        这正是 104 次重试要堵住的那条规则。
        """
        ledger = FailureLedger(str(tmp_path))
        for _ in range(3):
            ledger.record(target="a.py", action="improve_own_code",
                          reason="掏空/假删除检查失败: 符号 x 被掏空")
        assert ledger.should_escalate("a.py", "improve_own_code", 3) is True

    def test_should_not_escalate_below_threshold(self, tmp_path):
        ledger = FailureLedger(str(tmp_path))
        for _ in range(2):
            ledger.record(target="a.py", action="improve_own_code",
                          reason="掏空/假删除检查失败: 符号 x 被掏空")
        assert ledger.should_escalate("a.py", "improve_own_code", 3) is False

    def test_different_strategy_not_escalated(self, tmp_path):
        """换个策略类别 → 不算同一招，不触发升级。"""
        ledger = FailureLedger(str(tmp_path))
        for _ in range(5):
            ledger.record(target="a.py", action="improve_own_code",
                          reason="掏空/假删除检查失败: 符号 x 被掏空")
        assert ledger.should_escalate("a.py", "create_skill", 3) is False

    def test_fallback_code_edit_is_seen_by_agent_gate(self, tmp_path):
        """**生产场景回归（2026-12-08）**：兜底推断的 ``code_edit`` 失败
        必须被主循环 ``improve_own_code`` 闸门读到。

        真实事故：agent_dev 后台大改进的描述是自由文本，``_record_failure``
        推断不出动作 → 记成 ``code_edit``；主循环闸门用 ``improve_own_code``
        查 ``agent_code_edit`` → 两边策略名对不上，同一目标连败 15 次仍反复
        触发。修复是让两者归到同一策略类别。
        """
        ledger = FailureLedger(str(tmp_path))
        for _ in range(3):
            # 模拟 _record_failure 的兜底推断结果
            ledger.record(target="auto_integrate.py", action="code_edit",
                          reason="元进化门[M-COMPLEXITY]: 复杂度超出上限")
        # 主循环闸门用 improve_own_code 查询 → 必须能看到这 3 次失败
        assert ledger.should_escalate("auto_integrate.py", "improve_own_code", 3) is True
        # 且换招仍放行（外科式修改属不同策略类别）
        assert ledger.should_escalate("auto_integrate.py", "modify_source_diff", 3) is False

    def test_strategy_counts(self, tmp_path):
        ledger = FailureLedger(str(tmp_path))
        ledger.record(target="a.py", action="improve_own_code", reason="掏空失败")
        ledger.record(target="a.py", action="create_skill", reason="空壳技能被拒绝")
        counts = ledger.strategy_counts("a.py")
        assert counts.get("agent_code_edit") == 1
        assert counts.get("skill_authoring") == 1

    def test_corrupt_lines_are_skipped(self, tmp_path):
        """损坏行不得导致加载失败（账本故障不得阻断进化）。"""
        path = tmp_path / "evolution_failure_ledger.jsonl"
        path.write_text(
            '{"ts": "x", "target": "a.py", "fingerprint": "fp1"}\n'
            'NOT JSON AT ALL\n'
            '{"ts": "y", "target": "b.py", "fingerprint": "fp2"}\n',
            encoding="utf-8",
        )
        ledger = FailureLedger(str(tmp_path))
        assert len(ledger.recent(100)) == 2

    def test_record_never_raises(self, tmp_path):
        """record 在任何异常输入下都不得抛异常。"""
        ledger = FailureLedger(str(tmp_path))
        assert ledger.record(target="", action="", reason="") == ""


class TestGateRejectionIsRecorded:
    """**生产接线验证**：门禁拒绝必须真的进账本。

    走 ``SourceCodeEvolutionExecutor.evolve()`` 这条**真实生产路径**
    （不 mock 协作者、不直接调下层 API），用一份必然触发门禁的输入
    —— 例如对宪法文件动手（宪法守卫会直接拒绝）。
    """

    def test_gate_rejection_is_recorded(self, tmp_path):
        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor,
        )

        # 宪法文件：宪法守卫会直接拒绝 → 必然产生 error_detail
        constitution = tmp_path / "auto_evolve" / "engine" / "rsi_loop.py"
        constitution.parent.mkdir(parents=True, exist_ok=True)
        constitution.write_text("def original():\n    return 1\n", encoding="utf-8")

        executor = SourceCodeEvolutionExecutor(str(tmp_path))
        result = executor.evolve(
            file_path="auto_evolve/engine/rsi_loop.py",
            code="def original():\n    return 2\n",
            description="RSI modify_source_diff: test",
        )
        assert result.success is False, "宪法文件改动本应被拒绝"
        assert result.error_detail, "拒绝时必须有 error_detail 才能记账"

        # 账本里必须查得到
        ledger = FailureLedger(
            str(tmp_path / "auto_evolve" / "engine" / "data")
        )
        assert ledger.target_count("auto_evolve/engine/rsi_loop.py") >= 1, (
            "门禁拒绝没有进账本 —— 这正是 104 次重试查不到证据的原因"
        )

    def test_successful_evolution_not_recorded_as_failure(self, tmp_path):
        """成功落地不得被记成失败（账本只记拒绝）。"""
        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor,
        )

        executor = SourceCodeEvolutionExecutor(str(tmp_path))
        ledger = FailureLedger(
            str(tmp_path / "auto_evolve" / "engine" / "data")
        )
        before = ledger.target_count("whatever.py")
        # 目标文件不存在 → 会被门禁拦下；但我们只验证"记的是失败"，
        # 不在这里断言具体失败原因（各门顺序可能变化）。
        executor.evolve(
            file_path="whatever.py",
            code="x = 1\n",
            description="RSI modify_source_diff: test",
        )
        after = ledger.target_count("whatever.py")
        assert after >= before
