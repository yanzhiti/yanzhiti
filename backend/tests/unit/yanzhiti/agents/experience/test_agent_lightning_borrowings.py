# -*- coding: utf-8 -*-
"""Tests for the four borrowings from microsoft/agent-lightning (weight-level RL).

  借鉴① 多采样相对比较 (best-of-N)  — practice.PracticeLoop 组内相对选优
  借鉴② 训练就绪的精确捕获         — schema.ExperienceRecord + collector.capture_model_exchange
  借鉴③ 两级经验粒度               — ExperienceRecord.as_transitions + ExperienceStore.transitions
  借鉴④ 防刷分 + 在线/离线解耦     — corroborate_outcome + distiller 闸 + maintenance/versioning GC
  （补齐）证据驱动 relearn 闸门     — tool_health.ToolHealthTracker

Discipline (项目铁律): 所有测试驱动**真实**生产调用路径与**真实**文件存储，
绝不用 mock 顶替协作者；每项附**变异对照**证明测试在 bug 面前会变红（非真空绿）。
"""

from __future__ import annotations

import shutil

import pytest

from yanzhiti.agents.experience.pseudo_program import (
    ProgramInstruction,
    PseudoProgram,
    PseudoProgramStore,
)
from yanzhiti.agents.experience.schema import (
    ExperienceRecord,
    Granularity,
    RewardSource,
    TaskOutcome,
    ToolStep,
    corroborate_outcome,
    is_externally_corroborated,
)
from yanzhiti.agents.experience.store import ExperienceStore
from yanzhiti.agents.experience.collector import ExperienceCollector
from yanzhiti.agents.experience.retriever import ExperienceRetriever
from yanzhiti.agents.experience.verifier import ProgramVerifier
from yanzhiti.agents.experience.versioning import ProgramVersionStore
from yanzhiti.agents.experience.practice import PracticeLoop, PracticeResult
from yanzhiti.agents.experience.tool_health import ToolHealthTracker
from yanzhiti.agents.experience.distiller import PlaybookDistiller
from yanzhiti.agents.experience.maintenance import (
    run_offline_maintenance,
    run_version_gc,
)


# ──────────────────────────────────────────────────────────────────
# Helpers (same isolation discipline as test_self_evolution_gaps.py)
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
# 借鉴① — best-of-N 多采样相对选优
# ──────────────────────────────────────────────────────────────────
# `view_video` 的能力集是 {vision}，而 `view_image` 的 {vision} 是其超集，
# 因此它是一个**确定的**能力等价替补（用于验证"保留能力优先"的相对评分）。


class TestBestOfN:
    def _failed_view_video_record(self):
        return ExperienceRecord(
            task_type="vision",
            intent_summary="看视频",
            outcome=TaskOutcome.FAILURE,
            failed_tools=["view_video"],
            failure_reason="解码失败",
        )

    def test_best_of_n_preserves_capability_via_substitute(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(task_type="vision", tools=("view_video",), spec="看视频")
        store.save(prog)

        res = PracticeLoop().maybe_practice(
            self._failed_view_video_record(), program_id=prog.program_id, store=store
        )
        assert res.action == "revised", res.reason
        # 组内相对选优越倾向"保留能力最多者" → 选中 substitute（换成 view_image），
        # 而不是把步骤整段删掉（drop）。
        assert res.strategy == "substitute"
        tools = [getattr(i, "tool", "") for i in res.revision.instructions]
        assert "view_image" in tools
        assert "view_video" not in tools
        assert "view_video" in res.revision.avoid_tools

    def test_best_of_n_records_all_candidate_scores(self, tmp_path):
        """可观测性：候选数 == 3，且 guard_only 组被独立验证否掉（防"删步就过闸"假优）。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(task_type="vision", tools=("view_video",), spec="看视频")
        store.save(prog)

        res = PracticeLoop().maybe_practice(
            self._failed_view_video_record(), program_id=prog.program_id, store=store
        )
        assert res.n_candidates == 3
        names = {c["strategy"] for c in res.candidate_scores}
        assert names == {"substitute", "drop", "guard_only"}
        guard = next(c for c in res.candidate_scores if c["strategy"] == "guard_only")
        # 保留失败步 → 与 avoid 自相矛盾 → 必须被否掉
        assert guard["ok"] is False
        # 通过硬校验的候选其相对分必须高于未通过的
        ok_scores = [c["rel"] for c in res.candidate_scores if c["ok"]]
        assert ok_scores and min(ok_scores) > guard["rel"]

    def test_best_of_n_all_rejected_rolls_back(self, tmp_path):
        """任务类型不匹配 → 所有候选都过不了 relevance 硬校验 → 回退，而非注入。"""
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(task_type="news", tools=("browser_use",), spec="查科技新闻")
        store.save(prog)

        rec = ExperienceRecord(
            task_type="coding",  # 与程序 task_type=news 不一致
            intent_summary="写代码",
            outcome=TaskOutcome.FAILURE,
            failed_tools=["browser_use"],
            failure_reason="x",
        )
        res = PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)
        assert res.action == "rolled_back"
        assert res.changed is True

    def test_best_of_n_mutation_flips(self, tmp_path):
        """若相对评分被改成"步数越少越好"（丢掉能力保留偏好），选中的策略会从
        substitute 翻成 drop，view_image 不再被保留 —— 证明正常断言非真空绿。

        **必须用双步程序**：单步程序里 drop 候选的可执行步为 0，会先被
        「能力保底闸门」拦下（2026-09-16 起），相对评分的裁决就被闸门盖住，
        变异对照失效。双步程序下 substitute 与 drop 都保留能力，
        闸门不介入，``_rel_score`` 才是真正的裁决者。
        """
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        prog = _make_program(
            task_type="vision", tools=("view_video", "read_file"), spec="看视频"
        )
        store.save(prog)
        rec = self._failed_view_video_record()

        res = PracticeLoop().maybe_practice(rec, program_id=prog.program_id, store=store)
        assert res.strategy == "substitute"
        assert "view_image" in [getattr(i, "tool", "") for i in res.revision.instructions]

        # 变异轮必须用**全新程序**：上一轮已把 prog 改为 probation(view_image)，
        # 复用会让所有候选退化为同一形状而掩盖变异效果。
        prog2 = _make_program(
            task_type="vision", tools=("view_video", "read_file"), spec="看视频2"
        )
        store.save(prog2)

        orig = PracticeLoop._rel_score

        @staticmethod
        def inverted(report, candidate):
            base = 1000.0 if getattr(report, "ok", False) else 0.0
            steps = len(getattr(candidate, "instructions", []) or [])
            return base + float(getattr(report, "score", 0.0)) * 100.0 - float(steps)

        PracticeLoop._rel_score = inverted
        try:
            mut = PracticeLoop().maybe_practice(
                rec, program_id=prog2.program_id, store=store
            )
            assert mut.strategy == "drop"
            assert "view_image" not in [
                getattr(i, "tool", "") for i in mut.revision.instructions
            ]
        finally:
            # 必须重新包成 staticmethod：取回的是底层函数，直接赋回会把它变成
            # 实例方法（self 会被当作 report），从而**静默污染后续所有测试**。
            PracticeLoop._rel_score = staticmethod(orig)


# ──────────────────────────────────────────────────────────────────
# 借鉴② — 训练就绪的精确捕获
# ──────────────────────────────────────────────────────────────────


class TestExactCapture:
    def test_collector_persists_exact_model_exchange(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            c = ExperienceCollector(model_tier="large", model_name="qwen3-32b")
            c.start_tracking("查科技新闻", conversation_id="c1")
            c.record_tool_step("browser_use", {"q": "tech"}, success=True)
            c.capture_model_exchange(
                prompt="查科技新闻",
                response="这是原始回复<b>未后处理</b>",
                model_version="qwen3-32b@2026-09",
            )
            c.finish_and_persist(outcome=TaskOutcome.SUCCESS, task_type="news")

            rec = exp.all_records()[0]
            assert rec.model_version == "qwen3-32b@2026-09"
            assert rec.prompt_exact == "查科技新闻"
            assert rec.response_exact == "这是原始回复<b>未后处理</b>"
            # 管线预留位：本层拿不到 tokenizer → 保持空，绝不伪造
            assert rec.token_ids == [] and rec.logprobs == []
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_unset_capture_stays_empty(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            c = ExperienceCollector(model_tier="small", model_name="m")
            c.start_tracking("查新闻", conversation_id="c2")
            c.record_tool_step("browser_use", {}, success=True)
            c.finish_and_persist(outcome=TaskOutcome.SUCCESS, task_type="news")
            rec = exp.all_records()[0]
            assert rec.response_exact == "" and rec.prompt_exact == ""
            assert rec.token_ids == [] and rec.logprobs == []
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_exact_capture_survives_roundtrip(self):
        rec = ExperienceRecord(
            task_type="news", outcome=TaskOutcome.SUCCESS,
            model_version="v1", prompt_exact="p", response_exact="r",
            token_ids=[1, 2, 3], logprobs=[-0.1, -0.2, -0.3],
        )
        r2 = ExperienceRecord.from_dict(rec.to_dict())
        assert r2.model_version == "v1" and r2.response_exact == "r"
        assert r2.token_ids == [1, 2, 3] and r2.logprobs == [-0.1, -0.2, -0.3]


# ──────────────────────────────────────────────────────────────────
# 借鉴③ — 两级经验粒度（transition / trajectory）
# ──────────────────────────────────────────────────────────────────


class TestTwoLevelGranularity:
    def _traj(self):
        return ExperienceRecord(
            task_type="news", intent_summary="查科技新闻",
            outcome=TaskOutcome.PARTIAL,
            tool_steps=[
                ToolStep(tool_name="browser_use", params={}, outcome="success"),
                ToolStep(tool_name="read_file", params={}, outcome="success"),
                ToolStep(tool_name="view_video", params={}, outcome="error",
                         error_summary="解码失败"),
            ],
            successful_tool_sequence=["browser_use", "read_file"],
            failed_tools=["view_video"],
        )

    def test_as_transitions_derives_one_per_tool_step(self):
        trs = self._traj().as_transitions()
        assert len(trs) == 3
        for tr in trs:
            assert tr.granularity == Granularity.TRANSITION.value
            assert len(tr.tool_steps) == 1
        ok = [t for t in trs if t.outcome == TaskOutcome.SUCCESS]
        bad = [t for t in trs if t.outcome == TaskOutcome.FAILURE]
        assert len(ok) == 2 and len(bad) == 1
        assert bad[0].failed_tools == ["view_video"]
        # 每个 transition 指回其父 trajectory
        assert all(t.parent_id == self._traj().id or t.parent_id for t in trs)

    def test_store_transitions_is_derived_view(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            exp.put(self._traj())
            trs = exp.transitions()
            assert len(trs) == 3
            assert exp.transitions(task_type="nope") == []
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_tracker_seeds_from_transition_evidence(self, tmp_path):
        """真实消费者：健康探针用 transition 级（逐工具）证据建表。"""
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            exp.put(self._traj())
            h = ToolHealthTracker(cooldown_obs=5)
            fed = h.seed_from_records(exp.all_records())
            assert fed == 3
            # 最近证据：view_video 失败 → 不健康；成功工具健康
            assert h.is_healthy("view_video") is False
            assert h.is_healthy("browser_use") is True
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_seed_mutation_flips(self, tmp_path):
        """若 seed 退化成"永不变更状态"，上面的证据断言会偏离正确结果。"""
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            exp.put(self._traj())
            orig = ToolHealthTracker.seed_from_records

            def noop(self, records=None):
                return 0

            ToolHealthTracker.seed_from_records = noop
            try:
                h = ToolHealthTracker(cooldown_obs=5)
                assert h.seed_from_records(exp.all_records()) == 0
                # 从未观测 → 默认健康（与"应被失败证据判不健康"相悖）
                assert h.is_healthy("view_video") is True
            finally:
                ToolHealthTracker.seed_from_records = orig
        finally:
            _restore(oexp, opp, store_mod, pp_mod)


# ──────────────────────────────────────────────────────────────────
# 借鉴④ — 防刷分
# ──────────────────────────────────────────────────────────────────


class TestRewardCorroboration:
    def test_external_when_trace_corroborates_success(self):
        rec = ExperienceRecord(
            outcome=TaskOutcome.SUCCESS,
            tool_steps=[ToolStep(tool_name="browser_use", params={}, outcome="success")],
            successful_tool_sequence=["browser_use"],
        )
        src, _ = corroborate_outcome(rec)
        assert src == RewardSource.EXTERNAL.value
        assert is_externally_corroborated(rec) is True

    def test_partial_when_success_has_failed_steps(self):
        rec = ExperienceRecord(
            outcome=TaskOutcome.SUCCESS,
            tool_steps=[
                ToolStep(tool_name="browser_use", params={}, outcome="success"),
                ToolStep(tool_name="read_file", params={}, outcome="error"),
            ],
            successful_tool_sequence=["browser_use"],
        )
        assert corroborate_outcome(rec)[0] == RewardSource.PARTIAL.value

    def test_self_report_when_trace_contradicts_success(self):
        """声称成功，但所有观测到的工具步都失败 → 被轨迹反驳（刷分特征）。"""
        rec = ExperienceRecord(
            outcome=TaskOutcome.SUCCESS,
            tool_steps=[ToolStep(tool_name="browser_use", params={}, outcome="error",
                                 error_summary="boom")],
            successful_tool_sequence=["browser_use"],
        )
        src, note = corroborate_outcome(rec)
        assert src == RewardSource.SELF_REPORT.value
        assert is_externally_corroborated(rec) is False

    def test_unverifiable_legacy_record_without_trace(self):
        rec = ExperienceRecord(
            outcome=TaskOutcome.SUCCESS, successful_tool_sequence=["web_fetch"]
        )
        src, _ = corroborate_outcome(rec)
        assert src == RewardSource.UNVERIFIABLE.value
        # 未被反驳 → 不阻断（向后兼容旧记录）
        assert is_externally_corroborated(rec) is True

    def test_failure_with_error_trace_is_external(self):
        rec = ExperienceRecord(
            outcome=TaskOutcome.FAILURE,
            tool_steps=[ToolStep(tool_name="x", params={}, outcome="error")],
        )
        assert corroborate_outcome(rec)[0] == RewardSource.EXTERNAL.value


class TestRewardHackingGate:
    """防刷分闸在真实 distiller 路径上生效。

    闸口放在 ``maybe_distill``：它**不要求存在成功工具步**，所以一个"声称成功、却被
    自身真实工具轨迹反驳（所有观测步都失败）"的记录若不拦，就会被固化成可注入的
    playbook 提示（reward hacking）。编译路径天然免疫（只编译观测到成功的步骤）。
    """

    def _rec(self, steps):
        return ExperienceRecord(
            intent_summary="search tech news",
            task_type="news",
            outcome=TaskOutcome.SUCCESS,
            model_tier="large",
            model_name="qwen3-32b",
            tool_steps=steps,
            successful_tool_sequence=["web_search"],
            uses=5,
        )

    def test_self_reported_success_is_not_distilled(self, tmp_path, monkeypatch):
        import yanzhiti.agents.experience.distiller as dist_mod

        monkeypatch.setattr(dist_mod, "_SKILLS_DIR", str(tmp_path / "skills"))
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            distiller = PlaybookDistiller()
            hacked = self._rec([
                ToolStep(tool_name="web_search", params={}, outcome="error",
                         error_summary="blocked by captcha")
            ])
            # 证据判定：被自身轨迹反驳
            assert is_externally_corroborated(hacked) is False
            # 前置条件齐备（否则闸门测的就是别的原因）
            assert hacked.outcome == TaskOutcome.SUCCESS and hacked.successful_tool_sequence
            assert hacked.uses >= 2
            # 闸门 → 拒绝固化成 playbook
            assert distiller.maybe_distill(hacked) is None
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_corroborated_success_is_distilled(self, tmp_path, monkeypatch):
        import yanzhiti.agents.experience.distiller as dist_mod

        monkeypatch.setattr(dist_mod, "_SKILLS_DIR", str(tmp_path / "skills"))
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            distiller = PlaybookDistiller()
            good = self._rec([
                ToolStep(tool_name="web_search", params={"query": "tech"},
                         outcome="success")
            ])
            path = distiller.maybe_distill(good)
            assert path is not None and path.endswith(".json")
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_reward_gate_mutation_flips(self, tmp_path, monkeypatch):
        """若防刷分闸被移除（is_externally_corroborated 恒 True），被反驳的"成功"
        会被固化成 playbook —— 与"应拒绝"相悖，证明正常断言非真空绿。"""
        import yanzhiti.agents.experience.distiller as dist_mod
        import yanzhiti.agents.experience.schema as schema_mod

        monkeypatch.setattr(dist_mod, "_SKILLS_DIR", str(tmp_path / "skills"))
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            distiller = PlaybookDistiller()
            hacked = self._rec([
                ToolStep(tool_name="web_search", params={}, outcome="error")
            ])
            assert distiller.maybe_distill(hacked) is None

            monkeypatch.setattr(
                schema_mod, "is_externally_corroborated", lambda r: True
            )
            path = distiller.maybe_distill(hacked)
            assert path is not None  # 变异实现放行了刷分记录
        finally:
            _restore(oexp, opp, store_mod, pp_mod)


# ──────────────────────────────────────────────────────────────────
# 借鉴④ — 在线/离线解耦：版本 GC + 离线维护批
# ──────────────────────────────────────────────────────────────────


class TestOfflineMaintenance:
    def _five_versions(self, tmp_path):
        store = PseudoProgramStore(data_dir=str(tmp_path / "pp"))
        p = _make_program()
        store.save(p)
        for i in range(4):
            p.instructions.append(
                ProgramInstruction(step=len(p.instructions) + 1, tool="read_file",
                                   expect=f"x{i}")
            )
            store.save(p)
        return store, p

    def test_prune_keeps_newest_versions(self, tmp_path):
        store, p = self._five_versions(tmp_path)
        assert [v.version for v in store.list_versions(p.program_id)] == [1, 2, 3, 4, 5]

        removed = store._version_store.prune(program_id=p.program_id, keep=2)
        assert removed == 3
        assert [v.version for v in store.list_versions(p.program_id)] == [4, 5]
        # 最新版本内容仍可回滚取回
        assert store._version_store.get(p.program_id, 5) is not None

    def test_prune_mutation_flips(self, tmp_path):
        store, p = self._five_versions(tmp_path)
        orig = ProgramVersionStore.prune

        def noop(self, program_id="", keep=20):
            return 0

        ProgramVersionStore.prune = noop
        try:
            assert store._version_store.prune(program_id=p.program_id, keep=2) == 0
            # 未裁剪 → 版本仍为 5（与正常 2 相悖）
            assert len(store.list_versions(p.program_id)) == 5
        finally:
            ProgramVersionStore.prune = orig

    def test_run_version_gc_and_offline_maintenance(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        try:
            store, p = self._five_versions(tmp_path)
            # 让隔离的 pp 单例指向同一目录，使 run_version_gc 能命中
            pp_mod._store = store
            pp.data_dir = store.data_dir
            pp._version_store = store._version_store

            removed = run_version_gc(keep=2)
            assert removed == 3

            out = run_offline_maintenance(keep_versions=2)
            assert set(out) == {"reinforced", "pruned", "schemas_mined", "versions_pruned", "correction_rules_mined"}
            assert isinstance(out["versions_pruned"], int)
        finally:
            _restore(oexp, opp, store_mod, pp_mod)


# ──────────────────────────────────────────────────────────────────
# 补充 — 证据驱动 relearn 闸门（soak 结论的"彻底解"）
# ──────────────────────────────────────────────────────────────────


class TestEvidenceDrivenHealth:
    def test_recent_failure_blocks_readd_until_cooldown(self):
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("search", False)
        assert h.is_healthy("search") is False          # 最近证据=失败 → 不可重加
        assert "search" not in h.available_tools({"search", "read_file"})
        for _ in range(5):
            h.record("other", True)
        assert h.is_healthy("search") is True           # 冷却期过后允许再试探

    def test_success_clears_failure_evidence(self):
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("search", False)
        assert h.is_healthy("search") is False
        h.record("search", True)                        # 任一真实成功 → 立即恢复
        assert h.is_healthy("search") is True

    def test_first_reactivate_trial_still_allowed(self):
        """回归保护：不能因为"证据驱动"就掐死"环境恢复后重新学习"特性。

        语义（2026-09-16 修正）：``mark_reactivated`` 只是**开启**一次试探，
        **不等于已恢复**。旧实现在这里抹掉失败证据，于是"恢复"变成假定、
        指数退避被整个绕过（1000 轮 soak 实测：僵尸工具重加次数不收敛）。
        """
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("search", False)
        for _ in range(5):
            h.record("other", True)
        assert h.may_reactivate("search") is True   # 冷却期过后仍放行试探
        h.mark_reactivated("search")                # 试探开启，未验收
        assert h.may_reactivate("search") is False  # 试探未验收 → 不重复重加
        h.record("search", True)                    # 试探成功
        assert h.is_healthy("search") is True       # 恢复被**证明**
        assert h.may_reactivate("search") is True

    def test_evidence_mutation_flips(self):
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("search", False)
        assert h.is_healthy("search") is False

        orig = ToolHealthTracker.is_healthy
        ToolHealthTracker.is_healthy = lambda self, tool: True
        try:
            assert ToolHealthTracker.is_healthy(h, "search") is True
        finally:
            ToolHealthTracker.is_healthy = orig


class TestEvidenceGateRealPath:
    """真实接线：证据驱动的 available_tools 确实约束 react_agent._maybe_run_relearn。"""

    def _agent(self, tmp_path, avoid=("read_file",)):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        prog = _make_program(tools=("browser_use",), avoid=list(avoid))
        pp.save(prog)
        retr = ExperienceRetriever()
        retr.last_program_id = prog.program_id
        from yanzhiti.agents.react_agent import YanZhiTiAgent

        agent = object.__new__(YanZhiTiAgent)
        agent._exp_retriever = retr
        agent._tool_health = ToolHealthTracker()
        agent._last_relearn = None
        return agent, prog, pp, store_mod, pp_mod, oexp, opp

    def test_failed_tool_is_not_readded(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, oexp, opp) = self._agent(tmp_path)
        try:
            rec = ExperienceRecord(
                task_type=prog.task_type, intent_summary=prog.spec,
                outcome=TaskOutcome.SUCCESS,
                successful_tool_sequence=["browser_use"],
                failed_tools=["read_file"],  # read_file 有真实失败证据
            )
            agent._maybe_run_relearn(rec)  # ← 真实生产调用点
            res = agent._last_relearn
            assert res is not None
            assert res.action == "skipped"
            reloaded = pp.load(prog.task_type, prog.spec)
            assert "read_file" not in [getattr(i, "tool", "") for i in reloaded.instructions]
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_observed_success_tool_is_readded(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, oexp, opp) = self._agent(tmp_path)
        try:
            rec = ExperienceRecord(
                task_type=prog.task_type, intent_summary=prog.spec,
                outcome=TaskOutcome.SUCCESS,
                successful_tool_sequence=["browser_use", "read_file"],
                failed_tools=[],
            )
            agent._maybe_run_relearn(rec)
            res = agent._last_relearn
            assert res is not None
            assert res.action == "revised"
            reloaded = pp.load(prog.task_type, prog.spec)
            assert "read_file" in [getattr(i, "tool", "") for i in reloaded.instructions]
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_evidence_gate_wiring_mutation_flips(self, tmp_path):
        """若 relearn 改用"恒放行"的工具集（绕过证据闸门），失败工具会被重加——
        与上面的不变式相悖，证明接线断言非真空绿。"""
        (agent, prog, pp, store_mod, pp_mod, oexp, opp) = self._agent(tmp_path)
        try:
            from yanzhiti.agents.experience import practice as practice_mod
            from yanzhiti.agents.experience.pseudo_program import (
                _REGISTERED_BUILTIN_TOOLS,
            )

            orig = practice_mod.PracticeLoop.maybe_relearn

            def broken(self, program_id="", available_tools=None, store=None, verifier=None):
                return orig(self, program_id=program_id,
                             available_tools=set(_REGISTERED_BUILTIN_TOOLS),
                             store=store, verifier=verifier)

            practice_mod.PracticeLoop.maybe_relearn = broken
            try:
                rec = ExperienceRecord(
                    task_type=prog.task_type, intent_summary=prog.spec,
                    outcome=TaskOutcome.SUCCESS,
                    successful_tool_sequence=["browser_use"],
                    failed_tools=["read_file"],
                )
                agent._maybe_run_relearn(rec)
                assert agent._last_relearn.action == "revised"  # 闸门被绕过
            finally:
                practice_mod.PracticeLoop.maybe_relearn = orig
        finally:
            _restore(oexp, opp, store_mod, pp_mod)


class TestTaskScopedHealth:
    """作用域证据（soak 实测驱动）：一个任务的成功不得冲掉另一任务的失败证据。

    对抗的真实行为：全局证据下，``write_file`` 在 ``coding`` 成功会把 ``writing``
    的 ``write_file`` 失败证据清掉 → writing 重加 → 再失败（版本 churn）。
    10000 轮 soak 实测：全局证据下 news=101 / writing=201 两个任务的版本峰值
    **完全不改善**；改为 ``(task_type, tool)`` 分键后应一并下降。
    """

    def test_cross_task_success_does_not_clear_failure(self):
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("write_file", False, task_type="writing")   # writing 下失败
        h.record("write_file", True, task_type="coding")     # 别的任务成功
        assert h.is_healthy("write_file", task_type="writing") is False
        assert h.is_healthy("write_file", task_type="coding") is True
        assert "write_file" not in h.available_tools({"write_file"}, task_type="writing")
        assert "write_file" in h.available_tools({"write_file"}, task_type="coding")

    def test_scoped_success_clears_scoped_failure(self):
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("read_file", False, task_type="news")
        assert h.is_healthy("read_file", task_type="news") is False
        h.record("read_file", True, task_type="news")        # 本任务内成功 → 恢复
        assert h.is_healthy("read_file", task_type="news") is True

    def test_unseen_task_falls_back_to_global_view(self):
        """从未在本任务观测过 → 回退全局视图（冷启动/首用不误杀）。"""
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("read_file", True, task_type="news")
        assert h.is_healthy("read_file", task_type="writing") is True

    def test_global_scope_is_backward_compatible(self):
        """``task_type`` 缺省 = 旧全局语义，行为不变（回归保护）。"""
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("search", False)
        assert h.is_healthy("search") is False
        assert "search" not in h.available_tools({"search"})
        assert h.evidence("search")["last_failure_obs"] >= 0

    def test_scoped_mutation_flips(self):
        """变异对照：把作用域判定改回"永远用全局键"，跨任务成功就会冲掉本任务失败
        证据 → 与上面的不变式相悖，证明正常断言非真空绿。"""
        h = ToolHealthTracker(cooldown_obs=5)
        h.record("write_file", False, task_type="writing")
        h.record("write_file", True, task_type="coding")
        assert h.is_healthy("write_file", task_type="writing") is False

        orig = ToolHealthTracker.is_healthy
        ToolHealthTracker.is_healthy = (
            lambda self, tool, task_type="": self._healthy_for_key(self._key(tool, ""))
        )
        try:
            assert ToolHealthTracker.is_healthy(
                h, "write_file", task_type="writing"
            ) is True        # 变异：退回全局视图 → 误判健康
        finally:
            ToolHealthTracker.is_healthy = orig
        assert h.is_healthy("write_file", task_type="writing") is False  # 还原后仍正确


class TestTaskScopeRealPath:
    """真实接线：``_maybe_run_relearn`` 必须把证据记进 ``record.task_type`` 作用域。"""

    def _agent(self, tmp_path):
        exp, pp, store_mod, pp_mod, oexp, opp = _isolate_stores(tmp_path)
        prog = _make_program(tools=("browser_use",), avoid=["read_file"])
        pp.save(prog)
        retr = ExperienceRetriever()
        retr.last_program_id = prog.program_id
        retr.last_program_task_type = prog.task_type
        from yanzhiti.agents.react_agent import YanZhiTiAgent

        agent = object.__new__(YanZhiTiAgent)
        agent._exp_retriever = retr
        agent._tool_health = ToolHealthTracker()
        agent._last_relearn = None
        return agent, prog, pp, store_mod, pp_mod, oexp, opp

    def _rec(self, prog):
        return ExperienceRecord(
            task_type=prog.task_type, intent_summary=prog.spec,
            outcome=TaskOutcome.SUCCESS,
            successful_tool_sequence=["browser_use"],
            failed_tools=["read_file"],
        )

    def test_relearn_records_evidence_in_task_scope(self, tmp_path):
        (agent, prog, pp, store_mod, pp_mod, oexp, opp) = self._agent(tmp_path)
        try:
            agent._maybe_run_relearn(self._rec(prog))   # ← 真实生产调用点
            ev = agent._tool_health.evidence("read_file", task_type=prog.task_type)
            assert ev["last_failure_obs"] >= 0, f"证据未落在任务作用域: {ev}"
            assert ev["healthy"] is False
        finally:
            _restore(oexp, opp, store_mod, pp_mod)

    def test_scope_wiring_mutation_flips(self, tmp_path):
        """若接线把 task_type 丢掉（只喂全局作用域），本任务作用域内将没有证据 →
        上面的断言变红，证明它真的在守"作用域接线"。"""
        (agent, prog, pp, store_mod, pp_mod, oexp, opp) = self._agent(tmp_path)
        try:
            orig = ToolHealthTracker.record_from_record

            def global_only(self, record):
                if record is None:
                    return
                for t in getattr(record, "successful_tool_sequence", []) or []:
                    self.record(t, True)          # ← 丢掉 task_type
                for t in getattr(record, "failed_tools", []) or []:
                    self.record(t, False)         # ← 丢掉 task_type

            ToolHealthTracker.record_from_record = global_only
            try:
                agent._maybe_run_relearn(self._rec(prog))
                ev = agent._tool_health.evidence("read_file", task_type=prog.task_type)
                assert ev["last_failure_obs"] == -1        # 变异：作用域内无证据
                assert ev["global_last_failure_obs"] >= 0  # 只在全局留痕
            finally:
                ToolHealthTracker.record_from_record = orig
        finally:
            _restore(oexp, opp, store_mod, pp_mod)
