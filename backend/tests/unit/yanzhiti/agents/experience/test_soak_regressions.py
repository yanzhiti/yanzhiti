# -*- coding: utf-8 -*-
"""1000 轮自主进化压力 soak 的回归防线（2026-09-16）。

背景：把演进力闭环（ExperienceRecord → PracticeLoop → ProgramVerifier →
PseudoProgramStore/版本化）放进**非稳态压力环境**连跑 1000 轮 × 8 个随机种子。
原实现三项全部崩：

  ⑥-A **能力空心化**（最严重）：每次失败修订都"丢一条工具步 + 追加一条纯推理护栏"，
      几百轮后 5 个程序**全部**退化成 100% ``__reason__`` 步。那样的程序永远不会
      再失败（没有工具可失败），窗口成功率虚高到 **96.2%** —— 典型的记忆层
      reward hacking：**用放弃能力换取指标**。
  ⑥-B **程序膨胀**：护栏步重复追加（coding 程序 13 步全是护栏）；替补换名与
      relearn 重加都不查重，制造重复工具步。
  ⑥-C **退避被绕过**：``mark_reactivated`` 抹掉失败证据 → "恢复"变成**假定**，
      指数退避整个失效；且"在本任务里从未成功过"的工具（不适用）被当成
      "待恢复"反复重加，抖动翻倍。

铁律：全部驱动**真实**生产调用路径与**真实**文件存储，绝不 mock 协作者；
每条断言附**变异对照**（把修复改坏 → 断言必须变红），证明不是真空绿。
"""

from __future__ import annotations

import pytest

from yanzhiti.agents.experience.practice import PracticeLoop
from yanzhiti.agents.experience.pseudo_program import (
    ProgramInstruction,
    PseudoProgram,
    PseudoProgramStore,
)
from yanzhiti.agents.experience.schema import ExperienceRecord, TaskOutcome
from yanzhiti.agents.experience.tool_health import ToolHealthTracker


def _prog(tools, task_type="deliver", spec="交付", avoid=None):
    return PseudoProgram(
        spec=spec,
        task_type=task_type,
        instructions=[
            ProgramInstruction(step=i + 1, tool=t, expect="ok")
            for i, t in enumerate(tools)
        ],
        avoid_tools=avoid or [],
    )


def _failure(task_type, tools, reason="工具不可用"):
    return ExperienceRecord(
        task_type=task_type,
        intent_summary=task_type,
        outcome=TaskOutcome.FAILURE,
        failed_tools=list(tools),
        failure_reason=reason,
    )


# ──────────────────────────────────────────────────────────────────
# ⑥-A 能力保底：修订不得把程序清空为 0 条可执行步
# ──────────────────────────────────────────────────────────────────


class TestCapabilityFloor:
    def test_zero_exec_revision_is_refused(self, tmp_path):
        """唯一能过闸的候选是"删掉失败步"时，必须拒绝应用，保留上一个有能力的版本。

        send_file_to_user 的能力集 {deliver} 在注册表里**没有任何重叠**，
        因此替补必然为空 → 删除是唯一出路 → 修订后可执行步为 0。
        """
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _prog(["send_file_to_user"])
        store.save(prog)
        rec = _failure("deliver", ["send_file_to_user"], reason="投递失败")

        res = PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)

        assert res.action == "skipped", res.reason
        assert "能力保底" in res.reason
        # 磁盘上的程序必须原样保留（不能被掏空后写回）
        loaded = PseudoProgram.from_dict(
            next(d for d in store.list_all() if d.get("program_id") == prog.program_id)
        )
        tools = [getattr(i, "tool", "") for i in loaded.instructions]
        assert "send_file_to_user" in tools, tools

    def test_capability_floor_mutation_flips(self, tmp_path):
        """变异对照：把可执行步度量改成恒 1 → 闸门被架空 → 空心修订被写入磁盘。"""
        from yanzhiti.agents.experience import practice as practice_mod

        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _prog(["send_file_to_user"])
        store.save(prog)
        rec = _failure("deliver", ["send_file_to_user"], reason="投递失败")

        orig = practice_mod._exec_steps
        practice_mod._exec_steps = lambda p: 1
        try:
            mut = PracticeLoop().maybe_practice(
                rec, program_id=prog.program_id, store=store
            )
            assert mut.action == "revised", "变异后闸门必须失效（否则断言不承重）"
            tools = [getattr(i, "tool", "") for i in mut.revision.instructions]
            assert "send_file_to_user" not in tools, tools
        finally:
            practice_mod._exec_steps = orig


# ──────────────────────────────────────────────────────────────────
# ⑥-B 程序有界：护栏折叠 + 重加/替补不制造重复步
# ──────────────────────────────────────────────────────────────────


class TestProgramBounded:
    def test_repeated_revision_keeps_single_guard(self, tmp_path):
        """连续 4 次修订后，护栏步仍只能是 1 条，且不出现重复工具步。"""
        prog = _prog(["view_video", "read_file"], task_type="vision", spec="看视频")
        loop = PracticeLoop()
        rec = _failure("vision", ["view_video"], reason="解码失败")

        rev = prog
        for _ in range(4):
            rev = loop._revise(rev, rec, "substitute")

        guards = [i for i in rev.instructions if getattr(i, "tool", "") == "__reason__"]
        assert len(guards) <= 1, f"护栏步被重复追加: {len(guards)}"
        exec_tools = [
            getattr(i, "tool", "")
            for i in rev.instructions
            if getattr(i, "tool", "") != "__reason__"
        ]
        assert len(exec_tools) == len(set(exec_tools)), exec_tools

    def test_guard_collapse_mutation_flips(self, tmp_path):
        """变异对照：折叠标记改成一个不存在的串 → 护栏必须重新膨胀。"""
        from yanzhiti.agents.experience import practice as practice_mod

        prog = _prog(["view_video", "read_file"], task_type="vision", spec="看视频")
        rec = _failure("vision", ["view_video"], reason="解码失败")
        loop = PracticeLoop()

        orig_mark = practice_mod._GUARD_MARK
        practice_mod._GUARD_MARK = "__no_such_mark__"
        try:
            rev = prog
            for _ in range(4):
                rev = loop._revise(rev, rec, "substitute")
            guards = [
                i for i in rev.instructions if getattr(i, "tool", "") == "__reason__"
            ]
            assert len(guards) >= 2, "变异后护栏必须膨胀（否则断言不承重）"
        finally:
            practice_mod._GUARD_MARK = orig_mark

    def test_relearn_does_not_duplicate_step(self, tmp_path):
        """重加一个**已经在程序里**的工具：只解除回避，不再挂一条重复步。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _prog(["read_file"], task_type="news", spec="读新闻", avoid=["read_file"])
        store.save(prog)

        res = PracticeLoop().maybe_relearn(
            program_id=prog.program_id,
            available_tools={"read_file", "browser_use"},
            store=store,
        )

        assert res.action == "revised", res.reason
        tools = [
            getattr(i, "tool", "")
            for i in res.revision.instructions
            if getattr(i, "tool", "") != "__reason__"
        ]
        assert tools.count("read_file") == 1, tools
        assert "read_file" not in (res.revision.avoid_tools or [])


# ──────────────────────────────────────────────────────────────────
# ⑥-C 退避不被绕过 + 「不适用」≠「待恢复」
# ──────────────────────────────────────────────────────────────────


class TestProbeDiscipline:
    def test_never_worked_stops_probing(self):
        """在本作用域从未成功过、且已失败多次 → 判为不适用，停止试探。"""
        h = ToolHealthTracker(cooldown_obs=2)
        for _ in range(5):
            h.record("glob_search", False, task_type="news")
            for _ in range(50):
                h.record("other", True, task_type="news")
        assert h.may_reactivate("glob_search", "news") is False
        assert h.evidence("glob_search", "news")["never_worked"] is True

    def test_regressed_tool_keeps_probing(self):
        """**曾经成功过** = 退化（不是不适用），必须继续按退避试探，不能被永久除名。"""
        h = ToolHealthTracker(cooldown_obs=2)
        h.record("browser_use", True, task_type="news")
        for _ in range(3):
            h.record("browser_use", False, task_type="news")
            for _ in range(20):
                h.record("other", True, task_type="news")
        assert h.evidence("browser_use", "news")["never_worked"] is False
        assert h.may_reactivate("browser_use", "news") is True

    def test_never_worked_mutation_flips(self):
        """变异对照：阈值调到极大 → 不适用判定失效 → 又开始无休止试探。"""
        h = ToolHealthTracker(cooldown_obs=2, never_worked_trials=10_000)
        for _ in range(5):
            h.record("glob_search", False, task_type="news")
            for _ in range(50):
                h.record("other", True, task_type="news")
        assert h.may_reactivate("glob_search", "news") is True, (
            "变异后必须恢复试探（否则断言不承重）"
        )

    def test_backoff_survives_reactivation(self):
        """mark_reactivated 不得抹掉失败证据——否则『恢复』变假定、退避被绕过。"""
        h = ToolHealthTracker(cooldown_obs=10)
        h.record("shell", False, task_type="coding")
        for _ in range(10):
            h.record("other", True, task_type="coding")
        h.mark_reactivated("shell", task_type="coding")
        # 试探已开、未验收 → 不得再放行一次
        assert h.may_reactivate("shell", task_type="coding") is False
        # 试探失败 → 退避必须翻倍，而不是回到初始值
        h.record("shell", False, task_type="coding")
        assert h.evidence("shell", "coding")["backoff"] > 10
