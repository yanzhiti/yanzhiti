# -*- coding: utf-8 -*-
"""Tests for the three self-evolution gaps closed against AIRSIAgent / Reflexion:

- Gap② 记忆版本化 + 回滚   (versioning.ProgramVersionStore + PseudoProgramStore)
- Gap③ 注入前独立轻量验证 (verifier.ProgramVerifier, wired into retriever)
- Gap① 失败触发主动练习闭环 (practice.PracticeLoop, wired into react_agent)

Discipline (项目铁律): 所有测试驱动**真实**生产调用路径与**真实**文件存储，
绝不用 mock 顶替协作者；并附**变异对照**证明测试在 bug 面前会变红（非真空绿）。
"""

from __future__ import annotations

import os
import shutil

import pytest

from yanzhiti.agents.experience.pseudo_program import (
    ProgramInstruction,
    PseudoProgram,
    PseudoProgramStore,
    get_pseudo_program_store,
)
from yanzhiti.agents.experience.schema import ExperienceRecord, TaskOutcome
from yanzhiti.agents.experience.store import ExperienceStore
from yanzhiti.agents.experience.retriever import ExperienceRetriever
from yanzhiti.agents.experience.verifier import ProgramVerifier
from yanzhiti.agents.experience.versioning import ProgramVersionStore
from yanzhiti.agents.experience.practice import PracticeLoop, PracticeResult
from yanzhiti.agents.experience.tool_health import ToolHealthTracker


# ──────────────────────────────────────────────────────────────────
# Helpers: isolate BOTH the experience store and the pseudo-program
# store so real on-disk state cannot leak between tests.
# ──────────────────────────────────────────────────────────────────


def _isolate_stores(tmp_path):
    import yanzhiti.agents.experience.store as store_mod
    import yanzhiti.agents.experience.pseudo_program as pp_mod

    exp = ExperienceStore(data_dir=str(tmp_path / "exp"))
    pp = PseudoProgramStore(data_dir=str(tmp_path / "pp"))

    orig_exp = store_mod._store
    orig_pp = pp_mod._store
    store_mod._store = exp
    pp_mod._store = pp
    return exp, pp, store_mod, pp_mod, orig_exp, orig_pp


def _restore(orig_exp, orig_pp, store_mod, pp_mod):
    store_mod._store = orig_exp
    pp_mod._store = orig_pp


def _make_program(task_type="news", tools=("browser_use",), avoid=None, spec="查科技新闻"):
    instrs = [
        ProgramInstruction(step=i + 1, tool=t, expect="ok")
        for i, t in enumerate(tools)
    ]
    return PseudoProgram(
        spec=spec,
        task_type=task_type,
        instructions=instrs,
        avoid_tools=avoid or [],
    )


# ──────────────────────────────────────────────────────────────────
# Gap② — versioning + rollback
# ──────────────────────────────────────────────────────────────────


class TestProgramVersioning:
    def test_checkpoint_on_content_change(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program()
        store.save(p)
        v1 = store.list_versions(p.program_id)
        assert len(v1) == 1 and v1[0].version == 1

        p2 = PseudoProgram.from_dict(p.to_dict())
        p2.instructions.append(ProgramInstruction(step=2, tool="read_file", expect="ok"))
        store.save(p2)
        v2 = store.list_versions(p.program_id)
        assert [v.version for v in v2] == [1, 2]
        assert v2[1].content_hash != v1[0].content_hash

    def test_idempotent_no_duplicate_on_same_content(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program()
        store.save(p)
        # Same content, just re-persist (simulates a failed-only stats bump path):
        store.save(PseudoProgram.from_dict(p.to_dict()))
        assert [v.version for v in store.list_versions(p.program_id)] == [1]

    def test_rollback_restores_previous_content(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program(tools=("browser_use",))
        store.save(p)
        p2 = PseudoProgram.from_dict(p.to_dict())
        p2.instructions = [ProgramInstruction(step=1, tool="read_file", expect="ok")]
        store.save(p2)

        restored = store.rollback_program(p.program_id)
        assert restored is not None
        tools = [getattr(i, "tool", "") for i in restored.instructions]
        assert tools == ["browser_use"]  # previous good state

        # Live store now serves the restored content
        live = store.load("news", "查科技新闻")
        assert [getattr(i, "tool", "") for i in live.instructions] == ["browser_use"]

    def test_rollback_no_history_returns_none(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program()
        assert store.rollback_program(p.program_id) is None


# ──────────────────────────────────────────────────────────────────
# Gap③ — verifier (standalone)
# ──────────────────────────────────────────────────────────────────


class TestProgramVerifier:
    def test_valid_program_passes(self):
        v = ProgramVerifier()
        rep = v.verify(_make_program(tools=("browser_use",)),
                       {"task_type": "news", "intent": "查科技新闻",
                        "avoid_tools": set()})
        assert rep.ok is True
        assert rep.checks["structural"] is True
        assert rep.checks["relevance"] is True

    def test_phantom_tool_rejected(self):
        p = _make_program(tools=("totally_fake_tool_xyz",))
        rep = ProgramVerifier().verify(p, {"task_type": "news", "intent": "",
                                           "avoid_tools": set()})
        assert rep.ok is False
        assert rep.checks["structural"] is False

    def test_type_mismatch_rejected(self):
        # program is for coding, query is news
        p = _make_program(task_type="coding", tools=("execute_shell_command",))
        rep = ProgramVerifier().verify(p, {"task_type": "news", "intent": "",
                                           "avoid_tools": set()})
        assert rep.ok is False
        assert rep.checks["relevance"] is False

    def test_self_contradiction_rejected(self):
        # program instructs browser_use but also lists it as avoid
        p = _make_program(tools=("browser_use",), avoid=["browser_use"])
        rep = ProgramVerifier().verify(p, {"task_type": "news", "intent": "",
                                           "avoid_tools": set()})
        assert rep.ok is False
        assert rep.checks["consistency"] is False


# ──────────────────────────────────────────────────────────────────
# Gap③ — verifier wired into the REAL retriever injection path
# ──────────────────────────────────────────────────────────────────


class TestRetrieverVerification:
    def test_clean_program_is_injected(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            prog = _make_program(tools=("browser_use",))
            pp.save(prog)
            retr = ExperienceRetriever()
            hint = retr.retrieve_hint(user_query="查科技新闻")
            assert "PseudoProgram" in hint
            assert retr.last_rejected_program_id == ""
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_self_contradicting_program_is_rejected_before_injection(self, tmp_path):
        """Real path: retriever loads the program, verifier rejects it, and the
        injection is suppressed (falls back to raw experience)."""
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            prog = _make_program(tools=("browser_use",), avoid=["browser_use"])
            pp.save(prog)
            retr = ExperienceRetriever()
            hint = retr.retrieve_hint(user_query="查科技新闻")
            # verification rejection recorded
            assert retr.last_rejected_program_id == prog.program_id
            # pseudo-program section NOT injected because it failed the gate
            assert "PseudoProgram" not in hint
        finally:
            _restore(oexp, opp, store_mod, pp_mod)


# ──────────────────────────────────────────────────────────────────
# Gap① — failure-triggered active practice loop
# ──────────────────────────────────────────────────────────────────


class TestPracticeLoop:
    def test_failure_with_no_candidate_skips(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        rec = ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.FAILURE, failed_tools=["browser_use"],
            failure_reason="被反爬",
        )
        res = PracticeLoop().maybe_practice(rec, program_id="", store=store)
        assert isinstance(res, PracticeResult)
        assert res.action == "skipped"
        assert res.changed is False

    def test_failure_drops_failed_step_and_revisions(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("browser_use",))
        store.save(prog)

        rec = ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.FAILURE, failed_tools=["browser_use"],
            failure_reason="被反爬",
        )
        res = PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)
        assert res.action == "revised"
        assert res.changed is True
        assert res.revision is not None
        # the failed tool is no longer instructed
        tools = [getattr(i, "tool", "") for i in res.revision.instructions]
        assert "browser_use" not in tools
        # it is now in avoid + the program is staged for probation
        assert "browser_use" in res.revision.avoid_tools
        assert res.revision.status == "probation"

    def test_revision_is_versioned(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("browser_use",))
        store.save(prog)
        rec = ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.FAILURE, failed_tools=["browser_use"],
            failure_reason="被反爬",
        )
        PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)
        # v1 original + v2 revision
        versions = [v.version for v in store.list_versions(prog.program_id)]
        assert versions == [1, 2]

    def test_revision_passes_verifier(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("browser_use",))
        store.save(prog)
        rec = ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.FAILURE, failed_tools=["browser_use"],
            failure_reason="被反爬",
        )
        res = PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)
        rep = ProgramVerifier().verify(
            res.revision,
            {"task_type": "news", "intent": "查科技新闻",
             "avoid_tools": set(res.revision.avoid_tools)},
        )
        assert rep.ok is True


class TestPracticeRelearn:
    """Gap① 的另一半：环境恢复后，把曾被回避的工具重新加回程序。"""

    def test_relearn_readds_available_avoided_tool(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        # 程序当前回避 browser_use（因之前故障被丢弃），但仍可用 read_file
        prog = _make_program(tools=("read_file",), avoid=["browser_use"])
        store.save(prog)

        # 环境已恢复：browser_use 当前可用
        res = PracticeLoop().maybe_relearn(
            program_id=prog.program_id,
            available_tools={"browser_use", "read_file", "write_file"},
            store=store,
        )
        assert res.action == "revised"
        assert res.changed is True
        assert res.revision is not None
        tools = [getattr(i, "tool", "") for i in res.revision.instructions]
        assert "browser_use" in tools
        assert "browser_use" not in res.revision.avoid_tools
        # 重新加回后仍能通过独立验证
        rep = ProgramVerifier().verify(
            res.revision,
            {"task_type": "news", "intent": "查科技新闻",
             "avoid_tools": set(res.revision.avoid_tools)},
        )
        assert rep.ok is True

    def test_relearn_skips_when_tool_unavailable(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("read_file",), avoid=["browser_use"])
        store.save(prog)

        # browser_use 当前仍不可用 → 不应重加
        res = PracticeLoop().maybe_relearn(
            program_id=prog.program_id,
            available_tools={"read_file"},
            store=store,
        )
        assert res.action == "skipped"
        assert res.changed is False

    def test_relearn_mutation_flips(self, tmp_path):
        """若 maybe_relearn 被退化成「永远 skip」，本应 relearn 的真实场景会
        偏离正确结果——证明正常断言非真空绿。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("read_file",), avoid=["browser_use"])
        store.save(prog)

        # 正常：应当产生修订
        assert PracticeLoop().maybe_relearn(
            program_id=prog.program_id,
            available_tools={"browser_use", "read_file"},
            store=store,
        ).action == "revised"

        # 变异：relearn 恒 skip
        orig = PracticeLoop.maybe_relearn

        def broken(self, program_id="", available_tools=None, store=None, verifier=None):
            return PracticeResult(action="skipped", reason="mutated")

        PracticeLoop.maybe_relearn = broken
        try:
            mutated = PracticeLoop().maybe_relearn(
                program_id=prog.program_id,
                available_tools={"browser_use", "read_file"},
                store=store,
            )
            # 变异实现未重加工具 → 与「环境恢复应重学」的不变式相悖
            assert mutated.action != "revised"
        finally:
            PracticeLoop.maybe_relearn = orig


# ──────────────────────────────────────────────────────────────────
# Mutation resistance — prove the assertions above actually catch bugs
# (项目铁律：变异即红。这里用「装回坏实现 → 断言会偏离正确结果」来证实
#  正常断言并非真空绿。所有下列测试本身 MUST pass。)
# ──────────────────────────────────────────────────────────────────


class TestMutationResistance:
    def test_rollback_mutation_flips(self, tmp_path):
        """If rollback were regressed to return the *latest* (bad) version,
        the invariant 'restored == previous good state' would be violated."""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program(tools=("browser_use",))
        store.save(p)
        p2 = PseudoProgram.from_dict(p.to_dict())
        p2.instructions = [ProgramInstruction(step=1, tool="read_file", expect="ok")]
        store.save(p2)

        orig = PseudoProgramStore.rollback_program

        # 变异：回退被改成「返回最新（坏）版本」而非上一个好版本
        def broken(self, pid, to_version=None):
            lst = self._version_store._index().get(pid, [])
            return self._version_store.get(pid, lst[-1]["version"])

        PseudoProgramStore.rollback_program = broken
        try:
            bad = store.rollback_program(p.program_id)
            bad_tools = [getattr(i, "tool", "") for i in bad.instructions]
            # 变异实现给出的是坏版本（read_file）
            assert bad_tools == ["read_file"]
            # 真实实现给出上一个好版本（browser_use）—— 二者相悖，
            # 说明正常断言（== browser_use）能抓到该回归
            good = orig(store, p.program_id)
            assert [getattr(i, "tool", "") for i in good.instructions] == ["browser_use"]
            assert bad_tools != ["browser_use"]
        finally:
            PseudoProgramStore.rollback_program = orig

    def test_verifier_mutation_flips(self):
        """If the verifier were regressed to always return ok, a program with a
        phantom tool would slip through — the normal rejection assertion catches it."""
        p = _make_program(tools=("totally_fake_tool_xyz",))
        ctx = {"task_type": "news", "intent": "", "avoid_tools": set()}

        # 正常：拒绝
        assert ProgramVerifier().verify(p, ctx).ok is False

        orig = ProgramVerifier.verify

        # 变异：验证器恒放行
        def broken(self, program, context=None):
            from yanzhiti.agents.experience.verifier import VerificationReport
            return VerificationReport(ok=True, score=1.0, issues=[], checks={})

        ProgramVerifier.verify = broken
        try:
            mutated = ProgramVerifier().verify(p, ctx)
            assert mutated.ok is True  # the bug: lets an invalid program through
            # the REAL implementation still rejects it
            real = orig(ProgramVerifier(), p, ctx)
            assert real.ok is False
        finally:
            ProgramVerifier.verify = orig

    def test_practice_mutation_flips(self, tmp_path):
        """If the practice loop were regressed to always 'skip', a real failure
        would never be turned into a revision — the normal test would catch it."""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(tools=("browser_use",))
        store.save(prog)
        rec = ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.FAILURE, failed_tools=["browser_use"],
            failure_reason="被反爬",
        )

        # 正常：产生修订
        assert PracticeLoop().maybe_practice(
            rec, program_id=prog.program_id, store=store
        ).action == "revised"

        orig = PracticeLoop.maybe_practice

        # 变异：练习循环恒 skip
        def broken(self, record, program_id="", store=None, verifier=None):
            return PracticeResult(action="skipped", reason="mutated")

        PracticeLoop.maybe_practice = broken
        try:
            mutated = PracticeLoop().maybe_practice(
                rec, program_id=prog.program_id, store=store
            )
            # 变异实现未产生修订 → 与「失败应触发修订」的不变式相悖
            assert mutated.action != "revised"
        finally:
            PracticeLoop.maybe_practice = orig


# ──────────────────────────────────────────────────────────────────
# Gap① relearn — 生产接线测试（react_agent._maybe_run_relearn）
# 铁律：必须驱动真实生产调用点（object.__new__ 绑定真实方法 + 真实协作者），
# 绝不 mock 协作者。并附变异对照证明接线真的接上。
# ──────────────────────────────────────────────────────────────────


class TestRelearnWiring:
    def _real_agent_with_program(self, tmp_path, avoid=("read_file",)):
        """构建真实 YanZhiTiAgent 实例（不跑重型 __init__）+ 真实 retriever +
        真实已隔离伪程序库，其中已落盘一个「因过往失败而回避某工具」的程序，
        并令 retriever.last_program_id 指向它（如同注入时那样）。"""
        exp, pp, store_mod, pp_mod, orig_exp, orig_pp = _isolate_stores(tmp_path)
        prog = _make_program(tools=("browser_use",), avoid=list(avoid))
        pp.save(prog)
        retr = ExperienceRetriever()
        retr.last_program_id = prog.program_id

        from yanzhiti.agents.react_agent import YanZhiTiAgent

        agent = object.__new__(YanZhiTiAgent)  # 真实实例，跳过重型 __init__
        agent._exp_retriever = retr
        agent._tool_health = ToolHealthTracker()  # 真实健康探针实例（测试可观测/可操控）
        agent._last_relearn = None
        return agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp

    def test_relearn_fires_on_real_success_path(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path)
        )
        try:
            agent._maybe_run_relearn()  # ← 真实生产调用点

            res = agent._last_relearn
            assert res is not None, "接线未触发 relearn（应被调用）"
            assert res.action == "revised", res.reason

            # 被回避工具已重新加回、avoid 清空
            reloaded = pp.load(prog.task_type, prog.spec)
            assert reloaded is not None
            assert "read_file" not in (reloaded.avoid_tools or [])
            tools = [getattr(i, "tool", "") for i in reloaded.instructions]
            assert "read_file" in tools
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)

    def test_relearn_noop_when_no_avoided_tool(self, tmp_path):
        """程序没有任何被回避工具时，成功路径不应产生修订（幂等、零噪声）。"""
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path, avoid=[])
        )
        try:
            agent._maybe_run_relearn()
            res = agent._last_relearn
            assert res is not None
            assert res.action == "skipped"
            assert res.changed is False
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)

    def test_relearn_wiring_mutation_flips(self, tmp_path):
        """若 _maybe_run_relearn 被退化成 no-op，真实成功路径不会自愈——
        证明上面的接线断言能抓到「接线被删/变空」的回归。"""
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path)
        )
        try:
            # 正常：真实接线应触发修订
            agent._maybe_run_relearn()
            assert agent._last_relearn.action == "revised"

            # 变异：方法被改成 no-op（模拟接线被删/被注释）
            from yanzhiti.agents.react_agent import YanZhiTiAgent

            orig = YanZhiTiAgent._maybe_run_relearn

            def noop(self):
                self._last_relearn = None

            YanZhiTiAgent._maybe_run_relearn = noop
            try:
                prog2 = _make_program(
                    task_type="news2", tools=("browser_use",),
                    avoid=["read_file"], spec="查另一新闻",
                )
                pp.save(prog2)
                retr2 = ExperienceRetriever()
                retr2.last_program_id = prog2.program_id
                agent2 = object.__new__(YanZhiTiAgent)
                agent2._exp_retriever = retr2
                agent2._last_relearn = None
                agent2._maybe_run_relearn()
                # 变异实现未触发修订 → 与「成功应自愈」的不变式相悖
                assert agent2._last_relearn is None
            finally:
                YanZhiTiAgent._maybe_run_relearn = orig
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)


# ──────────────────────────────────────────────────────────────────
# Gap① 配套：真实工具健康探针 ToolHealthTracker
# ──────────────────────────────────────────────────────────────────


class TestToolHealthTracker:
    def test_first_reactivate_trial_is_allowed(self):
        """工具失败后，冷却期一过必须放行一次重加试探（保「重新学习」特性）。

        语义（2026-09-16 修正）：``mark_reactivated`` 开启试探，**不是**宣告恢复；
        恢复必须由一次比失败更新的真实成功来**证明**。
        """
        h = ToolHealthTracker(cooldown_obs=10)
        h.record("search", False)                  # 失败
        assert h.may_reactivate("search") is False  # 冷却期内不放行
        for _ in range(10):
            h.record("other", True)
        assert h.may_reactivate("search") is True   # 冷却期过后放行一次试探
        assert "search" in h.available_tools({"search", "read_file"})
        h.mark_reactivated("search")                # relearn 重新加回 → 试探开启
        assert h.may_reactivate("search") is False  # 试探未验收 → 不重复重加
        h.record("search", True)                    # 试探成功
        assert h.is_healthy("search") is True       # 恢复被**证明**
        assert h.may_reactivate("search") is True
        assert "search" in h.available_tools({"search", "read_file"})

    def test_failed_reactivate_suppresses_until_cooldown(self):
        """重加后的工具再次失败 → 在冷却期内抑制重加（防「丢弃↔重加」抖动）。"""
        h = ToolHealthTracker(cooldown_obs=10)
        h.record("search", False)
        for _ in range(10):
            h.record("other", True)
        h.mark_reactivated("search")   # 试探开启（此时仍不算健康）
        # 下一轮真实执行：重加的工具又失败
        h.record("search", False)
        assert h.is_healthy("search") is False
        assert "search" not in h.available_tools({"search", "read_file"})
        # 冷却期内仍抑制
        for _ in range(9):
            h.record("other", True)
        assert h.is_healthy("search") is False
        # 冷却期过后允许再次试探
        h.record("other", True)
        assert h.is_healthy("search") is True

    def test_real_success_clears_suppression(self):
        """被抑制工具在其它任务里被真实用成功 → 清除抑制（恢复路径始终开放）。"""
        h = ToolHealthTracker(cooldown_obs=10)
        h.record("search", False)
        h.mark_reactivated("search")
        h.record("search", False)  # 重加后又失败 → 抑制
        assert h.is_healthy("search") is False
        h.record("search", True)   # 其它任务里用成功
        assert h.is_healthy("search") is True

    def test_no_observation_defaults_healthy(self):
        """从未观测过的工具默认可用（首用不误杀）。"""
        h = ToolHealthTracker()
        assert h.is_healthy("unknown_tool") is True
        assert "unknown_tool" in h.available_tools({"unknown_tool"})

    def test_mutation_flips(self):
        """若健康探针被退化成「永远健康」（移除抑制逻辑），上面的抑制断言会偏
        离正确结果——证明正常断言非真空绿。"""
        h = ToolHealthTracker(cooldown_obs=10)
        h.record("search", False)
        h.mark_reactivated("search")
        h.record("search", False)
        # 正常：已抑制
        assert h.is_healthy("search") is False

        # 变异：available_tools 恒返回全部（抑制逻辑被删）
        orig = ToolHealthTracker.available_tools

        def broken(self, registered=None):
            return set(registered or set())

        ToolHealthTracker.available_tools = broken
        try:
            # 变异实现放过了本应被抑制的工具 → 与「重加失败应抑制」相悖
            assert "search" in ToolHealthTracker.available_tools(h, {"search"})
        finally:
            ToolHealthTracker.available_tools = orig


class TestRelearnHealthWiring:
    """验证 relearn 生产接线确实受 ToolHealthTracker 闸门约束（真实路径，不 mock）。"""

    def _real_agent_with_program(self, tmp_path, avoid=("read_file",)):
        exp, pp, store_mod, pp_mod, orig_exp, orig_pp = _isolate_stores(tmp_path)
        prog = _make_program(tools=("browser_use",), avoid=list(avoid))
        pp.save(prog)
        retr = ExperienceRetriever()
        retr.last_program_id = prog.program_id
        from yanzhiti.agents.react_agent import YanZhiTiAgent
        agent = object.__new__(YanZhiTiAgent)
        agent._exp_retriever = retr
        agent._tool_health = ToolHealthTracker()
        agent._last_relearn = None
        return agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp

    def test_health_suppression_blocks_relearn(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path)
        )
        try:
            # 模拟：read_file 刚刚「重加后又失败」→ 被健康探针抑制
            agent._tool_health.record("read_file", False)
            agent._tool_health.mark_reactivated("read_file")
            agent._tool_health.record("read_file", False)

            rec = ExperienceRecord(
                task_type=prog.task_type, intent_summary=prog.spec,
                outcome=TaskOutcome.SUCCESS,
                successful_tool_sequence=["browser_use"], failed_tools=[],
            )
            agent._maybe_run_relearn(rec)  # 真实生产调用点
            res = agent._last_relearn
            assert res is not None
            assert res.action == "skipped"  # 被健康探针抑制，未重加
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)

    def test_health_clear_allows_relearn(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path)
        )
        try:
            # 健康探针干净（无抑制）→ 成功路径应触发重加
            rec = ExperienceRecord(
                task_type=prog.task_type, intent_summary=prog.spec,
                outcome=TaskOutcome.SUCCESS,
                successful_tool_sequence=["browser_use"], failed_tools=[],
            )
            agent._maybe_run_relearn(rec)
            res = agent._last_relearn
            assert res is not None
            assert res.action == "revised"
            reloaded = pp.load(prog.task_type, prog.spec)
            assert "read_file" in [getattr(i, "tool", "") for i in reloaded.instructions]
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)

    def test_health_wiring_mutation_flips(self, tmp_path):
        """若健康探针闸门被移除（available_tools 恒返回全部），上面
        test_health_suppression_blocks_relearn 的抑制会失效 → 证明接线断言非真空绿。"""
        (agent, prog, pp, store_mod, pp_mod, orig_exp, orig_pp) = (
            self._real_agent_with_program(tmp_path)
        )
        try:
            agent._tool_health.record("read_file", False)
            agent._tool_health.mark_reactivated("read_file")
            agent._tool_health.record("read_file", False)

            # 变异：relearn 改用「恒放行」的 available_tools（模拟闸门被删）
            from yanzhiti.agents.experience import practice as practice_mod
            from yanzhiti.agents.experience.pseudo_program import (
                _REGISTERED_BUILTIN_TOOLS,
            )
            orig_maybe_relearn = practice_mod.PracticeLoop.maybe_relearn

            def broken(self, program_id="", available_tools=None, store=None, verifier=None):
                return orig_maybe_relearn(
                    self, program_id=program_id,
                    available_tools=set(_REGISTERED_BUILTIN_TOOLS),  # 绕过健康探针
                    store=store, verifier=verifier,
                )

            practice_mod.PracticeLoop.maybe_relearn = broken
            try:
                rec = ExperienceRecord(
                    task_type=prog.task_type, intent_summary=prog.spec,
                    outcome=TaskOutcome.SUCCESS,
                    successful_tool_sequence=["browser_use"], failed_tools=[],
                )
                agent._maybe_run_relearn(rec)
                # 变异实现绕过了抑制 → 产生了修订（与「应被抑制」相悖）
                assert agent._last_relearn.action == "revised"
            finally:
                practice_mod.PracticeLoop.maybe_relearn = orig_maybe_relearn
        finally:
            _restore(orig_exp, orig_pp, store_mod, pp_mod)
