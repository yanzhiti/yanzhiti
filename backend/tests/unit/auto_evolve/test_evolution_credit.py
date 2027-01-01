# -*- coding: utf-8 -*-
"""进化效果信用归因 —— 修复「凭空发正信号导致的信用分配塌缩」。

真实数据取证（2026-10-08， ``auto_evolve/engine/data/evolution_state.jsonl``，
append-only 快照去重后 336 条独立动作）：

* 63.1% (212/336) 的动作 ``times_effective == times_triggered`` →
  ``effectiveness_score`` 恒为 1.0 → 永远够不到「触发≥5 次且 score<0.2」的
  降级门槛，进化**永远不知道某个动作没用**；
* 34.8% (117/336) 的 target 是多工具串（``"search_documents、fetch_webpage"``），
  在全等匹配口径下永远接收不到单工具反馈；
* 单动作 ``times_triggered`` 累积到 **925151** 次（无每轮去重）。

根因只有一个：信用不按证据发放。修复后三条契约：
1. 正/负信号都必须带 ``evidence`` 字段标明来源，否则拒收；
2. 同轮同证据通道只计一次；
3. target 按原子工具名匹配（旧全等语义的超集，不丢历史行为）。

（文献对照：UIUC/IBM *TRIAGE* —— 「typed failure signal + falsifiable contract」；
 核心结论亦是「收益只会来自可恢复的执行缺陷」。）
"""
from __future__ import annotations

import os
import shutil

import pytest

REPO_DATA = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "auto_evolve", "engine", "data")
)


def _store(tmp_path, name="evo_state_store"):
    """用真实 EvolutionStateStore（不 mock）构造每个用例独立的存储。"""
    from auto_evolve.engine.evo_state import EvolutionStateStore

    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)
    return EvolutionStateStore(str(d))


def _evo(store, action_id):
    return next(e for e in store.all() if e.action_id == action_id)


# ────────────────────────── 1. target 归一化 ──────────────────────────


class TestSplitTargetTerms:
    """多工具 target 必须能被拆成原子工具名，且不丢全等语义。"""

    def test_multi_tool_target_yields_atomic_terms(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("search_documents、fetch_webpage")
        assert {"search_documents", "fetch_webpage"} <= terms

    def test_full_original_string_is_retained(self):
        """保证新口径是旧「全等匹配」的**超集**：历史行为不能丢。"""
        from auto_evolve.engine.evo_state import split_target_terms

        raw = "search_documents、fetch_webpage 及外部依赖访问层"
        assert raw in split_target_terms(raw)

    def test_comma_separated(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("search_documents, fetch_webpage")
        assert {"search_documents", "fetch_webpage"} <= terms

    def test_single_token_not_mangled(self):
        from auto_evolve.engine.evo_state import split_target_terms

        assert "parse_json" in split_target_terms("parse_json")

    def test_empty_and_none(self):
        from auto_evolve.engine.evo_state import split_target_terms

        assert split_target_terms("") == set()
        assert split_target_terms(None) == set()


class TestGetByTargetNormalized:
    """get_by_target 改用原子工具名交集匹配。"""

    def test_multi_tool_action_found_by_single_tool(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied(
            "improve_own_code", "search_documents、fetch_webpage",
            {}, "real reason", 1,
        )
        assert [e.action_id for e in store.get_by_target("search_documents")] == [aid]

    def test_exact_full_target_still_matches(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied(
            "improve_own_code", "search_documents、fetch_webpage",
            {}, "real reason", 1,
        )
        full = "search_documents、fetch_webpage"
        assert [e.action_id for e in store.get_by_target(full)] == [aid]

    def test_unrelated_tool_returns_empty(self, tmp_path):
        store = _store(tmp_path)
        store.record_applied("improve_own_code", "send_email", {}, "r", 1)
        assert store.get_by_target("totally_unrelated_tool") == []

    def test_ineffective_actions_excluded_from_attribution(self, tmp_path):
        """已降级的动作不再参与归因（保持旧契约，别把已死的动作又拉回来）。"""
        store = _store(tmp_path)
        aid = store.record_applied("add_retry_rule", "parse_json", {"n": 1}, "r", 1)
        for r in range(1, 7):
            store.update_effectiveness(
                [{"tool_name": "parse_json", "success": False,
                  "evidence": "error_ledger_failure", "failure_type": "bad_json"}],
                round_no=r,
            )
        assert (store._applied[0].action_type, store._applied[0].target) in (
            store.ineffective_targets()
        ), "连续 6 轮真实负证据后应被降级"
        assert store.get_by_target("parse_json") == []
        assert _evo(store, aid).status == "ineffective"


# ────────────────────────── 2. 证据门禁 ──────────────────────────


class TestEvidenceGating:
    """无 evidence 的信号一律拒收 —— 这正是旧实现出错的地方。"""

    def test_positive_without_evidence_is_rejected(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("add_retry_rule", "search_documents", {"r": 1}, "x", 1)
        before = _evo(store, aid).times_triggered
        summary = store.update_effectiveness(
            [{"tool_name": "search_documents", "success": True}], round_no=10,
        )
        assert summary["rejected_no_evidence"] == 1
        assert summary["updated_this_round"] == 0
        assert _evo(store, aid).times_triggered == before

    def test_negative_without_evidence_is_rejected(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "send_email", {"t": 1}, "x", 1)
        before = _evo(store, aid).times_triggered
        summary = store.update_effectiveness(
            [{"tool_name": "send_email", "success": False}], round_no=11,
        )
        assert summary["rejected_no_evidence"] == 1
        assert _evo(store, aid).times_triggered == before

    def test_negative_with_evidence_credited_and_typed(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "send_email", {"t": 1}, "x", 1)
        before = _evo(store, aid).times_triggered
        summary = store.update_effectiveness(
            [{"tool_name": "send_email", "success": False,
              "evidence": "error_ledger_failure",
              "failure_type": "smtp_auth_error"}],
            round_no=12,
        )
        assert summary["negative_count"] == 1
        assert summary["rejected_no_evidence"] == 0
        evo = _evo(store, aid)
        assert evo.times_triggered == before + 1
        assert evo.times_effective == 0
        assert "smtp_auth_error" in evo.failure_types

    def test_positive_with_evidence_credited(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("improve_own_code", "fetch_webpage", {}, "x", 1)
        summary = store.update_effectiveness(
            [{"tool_name": "fetch_webpage", "success": True,
              "evidence": "recovered_no_longer_failing"}],
            round_no=13,
        )
        assert summary["positive_count"] == 1
        evo = _evo(store, aid)
        assert evo.times_triggered == 1 and evo.times_effective == 1


# ────────────────────────── 3. 每轮去重 ──────────────────────────


class TestRoundDedup:
    """同一轮同一证据通道只计一次（旧实现曾累积到 925151 次）。"""

    def test_same_round_same_channel_credited_once(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "parse_json", {"a": 1}, "x", 1)
        fb = [{"tool_name": "parse_json", "success": False,
               "evidence": "error_ledger_failure", "failure_type": "bad_json"}]
        store.update_effectiveness(fb, round_no=20)
        store.update_effectiveness(fb, round_no=20)
        store.update_effectiveness(fb, round_no=20)
        assert _evo(store, aid).times_triggered == 1

    def test_different_channel_same_round_credited_twice(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "parse_json", {"a": 1}, "x", 1)
        store.update_effectiveness(
            [{"tool_name": "parse_json", "success": False,
              "evidence": "error_ledger_failure"}], round_no=21,
        )
        store.update_effectiveness(
            [{"tool_name": "parse_json", "success": False,
              "evidence": "feedback_failure"}], round_no=21,
        )
        # 两个不同来源的失败是两条独立证据，不能互相吞掉
        assert _evo(store, aid).times_triggered == 2

    def test_next_round_credited_again(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "parse_json", {"a": 1}, "x", 1)
        fb = [{"tool_name": "parse_json", "success": False,
               "evidence": "error_ledger_failure"}]
        store.update_effectiveness(fb, round_no=30)
        store.update_effectiveness(fb, round_no=31)
        assert _evo(store, aid).times_triggered == 2

    def test_negative_counting_covers_multi_action_branch(self, tmp_path):
        """多动作 + 负信号走的是另一条分支；摘要必须如实计数。

        （补丁过程中曾在这里漏计数：状态真的改了，摘要却报 negative=0，
          只有真实数据演算才发现 —— 单测补在这里。）
        """
        store = _store(tmp_path)
        store.record_applied("add_retry_rule", "search_documents", {"a": 1}, "x", 1)
        store.record_applied("update_config", "search_documents", {"b": 2}, "y", 2)
        summary = store.update_effectiveness(
            [{"tool_name": "search_documents", "success": False,
              "evidence": "error_ledger_failure", "failure_type": "timeout"}],
            round_no=50,
        )
        assert summary["negative_count"] == 1, summary
        assert summary["updated_this_round"] == 1, summary
        assert summary["skipped_duplicate_or_dead"] == 0, summary
        # 且确实只给「最近活跃的那一个」记了账
        credited = [e for e in store.all() if e.times_triggered == 1]
        assert len(credited) == 1

    def test_positive_signal_in_multi_action_branch_goes_to_single_anchor(self, tmp_path):
        """多动作 + 正信号也只给单点记账。

        回归测试信用稀释：旧实现一次工具恢复会给同一 target 的 66 条历史动作
        同时 +1（真实数据 round4 恢复 → +66 正信号），信用被稀释到失去判别力。
        修复后无论正负，一条信号只给「最近应用的那一条动作」记账。
        """
        store = _store(tmp_path)
        store.record_applied("add_retry_rule", "search_documents", {"a": 1}, "x", 1)
        store.record_applied("update_config", "search_documents", {"b": 2}, "y", 2)
        summary = store.update_effectiveness(
            [{"tool_name": "search_documents", "success": True,
              "evidence": "recovered_no_longer_failing"}],
            round_no=60,
        )
        assert summary["positive_count"] == 1, summary
        assert summary["updated_this_round"] == 1, summary
        assert summary["skipped_duplicate_or_dead"] == 0, summary
        credited = [e for e in store.all() if e.times_triggered == 1]
        assert len(credited) == 1, "正信号绝不能再扩散到所有匹配动作"
        # 且给的是「最近应用的那一条」（applied_round=2 的 update_config）
        assert credited[0].applied_round == 2

    def test_trigger_reports_whether_it_actually_changed_state(self, tmp_path):
        store = _store(tmp_path)
        aid = store.record_applied("update_config", "parse_json", {"a": 1}, "x", 1)
        assert store.trigger(aid, False, round_no=40, channel="ch1") is True
        assert store.trigger(aid, False, round_no=40, channel="ch1") is False
        assert store.trigger("not-exist-aid", False, round_no=41, channel="ch1") is False


# ───────────────────── 4. rsi_loop 的证据构造（生产方法） ─────────────────────


def _loop():
    """在真实 RSILoopController 类上调真实方法（只跳过 __init__ 的重依赖装配）。"""
    from auto_evolve.engine.rsi_loop import RSILoopController

    loop = RSILoopController.__new__(RSILoopController)
    loop._prev_failed_tools = set()
    loop.archive = None
    return loop


class TestBuildCreditEvidence:
    def test_real_failure_observations_become_typed_evidence(self):
        loop = _loop()
        rows = loop._build_credit_evidence({
            "observations": [
                {"source": "feedback", "kind": "D1", "tool": "search_documents"},
                {"source": "error_ledger", "kind": "sig-abc", "tool": "parse_json"},
                {"source": "code_quality", "tool": "some_other_thing"},
            ],
        })
        by_tool = {r["tool_name"]: r for r in rows}
        assert by_tool["search_documents"]["evidence"] == "feedback_failure"
        assert by_tool["search_documents"]["success"] is False
        assert by_tool["search_documents"]["failure_type"] == "D1"
        assert by_tool["parse_json"]["evidence"] == "error_ledger_failure"
        assert by_tool["parse_json"]["failure_type"] == "sig-abc"
        # 非失败观测不产生任何信用
        assert "some_other_thing" not in by_tool

    def test_healthy_tool_gets_no_fabricated_positive(self):
        """回归测试：被删掉的旧行为 —— 「本轮没看到失败」被当成「进化生效」。

        旧实现会对所有未出现负样本的目标无条件发正信号，导致 63.1% 的动作
        恒为 100% 有效。现在健康工具不得产生任何行。
        """
        loop = _loop()
        rows = loop._build_credit_evidence({
            "observations": [{"source": "code_quality", "tool": "clean_tool"}],
        })
        assert rows == []

    def test_recovery_differential_produces_positive(self):
        """上轮失败、本轮不再失败 → 唯一诚实的正证据。"""
        loop = _loop()
        loop._prev_failed_tools = {"search_documents"}
        # 本轮还在失败 → 只有负信号，没有正信号
        still = loop._build_credit_evidence({
            "observations": [{"source": "feedback", "tool": "search_documents"}],
        })
        assert [r["success"] for r in still] == [False]
        # 本轮不再失败 → 恢复差分正信号
        recovered = loop._build_credit_evidence({"observations": []})
        assert recovered == [{
            "tool_name": "search_documents",
            "success": True,
            "evidence": "recovered_no_longer_failing",
        }]
        # 恢复差分只发一次：再跑一轮不得重复记账
        second = loop._build_credit_evidence({"observations": []})
        assert second == []

    def test_adopted_proposal_is_positive_evidence(self):
        loop = _loop()
        rows = loop._build_credit_evidence({
            "validated": [
                {"target": "fetch_webpage", "should_adopt": True},
                {"target": "should_not_count", "should_adopt": False},
            ],
        })
        assert rows == [{
            "tool_name": "fetch_webpage",
            "success": True,
            "evidence": "adopted_proposal",
        }]

    def test_executed_action_is_positive_evidence_via_real_archive(self, tmp_path):
        """正信号 C：走真实 EvolutionArchive，而不是假 dict。"""
        from auto_evolve.engine.archive import ArchiveEntry, EvolutionArchive

        archive = EvolutionArchive(str(tmp_path / "archive"))
        entry = ArchiveEntry(
            entry_id="", round=1, weakness={}, validation_result={},
            proposal={"evolution_actions": [
                {"target": "send_email", "result": "源码diff进化成功: mailer.py"},
            ]},
        )
        entry_id = archive.record(entry)

        loop = _loop()
        loop.archive = archive
        rows = loop._build_credit_evidence({"adopted": [entry_id]})
        assert rows == [{
            "tool_name": "send_email", "success": True, "evidence": "action_executed",
        }]

    def test_failed_action_result_yields_no_positive(self, tmp_path):
        from auto_evolve.engine.archive import ArchiveEntry, EvolutionArchive

        archive = EvolutionArchive(str(tmp_path / "archive2"))
        entry_id = archive.record(ArchiveEntry(
            entry_id="", round=2, weakness={}, validation_result={},
            proposal={"evolution_actions": [
                {"target": "send_email", "result": "执行失败: FileNotFoundError"},
            ]},
        ))
        loop = _loop()
        loop.archive = archive
        assert loop._build_credit_evidence({"adopted": [entry_id]}) == []

    def test_every_row_carries_evidence(self):
        """不变式：任何一行都必须带 evidence，否则 update_effectiveness 会拒收。"""
        loop = _loop()
        loop._prev_failed_tools = {"search_documents"}
        rows = loop._build_credit_evidence({
            "observations": [
                {"source": "feedback", "kind": "D1", "tool": "fetch_webpage"},
            ],
            "validated": [{"target": "fetch_webpage", "should_adopt": True}],
        })
        assert rows, "本例必须产生行，否则这条断言是空的"
        assert all(r.get("evidence") for r in rows)


# ───────────────── 5. 真实数据：证明 patch 有非平凡影响 ─────────────────


def _copy_real_state(tmp_path):
    src = os.path.join(REPO_DATA, "evolution_state.jsonl")
    if not os.path.exists(src):
        pytest.skip("缺少真实进化状态数据: %s" % src)
    dst_dir = tmp_path / "real_state"
    dst_dir.mkdir(parents=True, exist_ok=True)
    # 只读真实数据 → 复制到 tmp 再操作，绝不写仓库里的文件
    shutil.copyfile(src, dst_dir / "evolution_state.jsonl")
    from auto_evolve.engine.evo_state import EvolutionStateStore

    return EvolutionStateStore(str(dst_dir)), open(
        os.path.join(REPO_DATA, "errors.jsonl"), encoding="utf-8", errors="replace"
    )


class TestRealDataAttribution:
    """在仓库真实积累的数据上验证归因变化，防止「只为合成数据通过」。"""

    def test_multi_tool_targets_become_attributable(self, tmp_path):
        store, fh = _copy_real_state(tmp_path)
        with fh:
            import json
            failing_tools = {
                str(json.loads(line).get("tool_name", "")).strip()
                for line in fh if line.strip()
            }
        failing_tools.discard("")
        assert failing_tools, "真实失败账本里必须至少有一个工具名"

        active = store.all_active()
        exact = {e.action_id for e in active if e.target in failing_tools}
        normalized = set()
        for tool in failing_tools:
            normalized |= {e.action_id for e in store.get_by_target(tool)}

        if not exact:
            pytest.skip(
                "真实数据里已没有「target 恰等于失败工具名」的 active 动作 —— "
                "归因样本枯竭（账本轮转）；归一化本身仍由合成用例覆盖"
            )
        assert exact < normalized, (
            "归一化匹配必须是旧全等匹配的严格超集；"
            f"exact={len(exact)} normalized={len(normalized)}"
        )
        # 真实数据实测净增 +76 条；留足余量防止未来的小型数据集让断言变空转
        assert len(normalized - exact) >= 30

    def test_previously_dead_actions_now_receive_signal(self, tmp_path):
        """真实数据里 62 条动作从未收到过任何信号，其中多工具 target 现已可达。"""
        store, fh = _copy_real_state(tmp_path)
        fh.close()
        from auto_evolve.engine.evo_state import split_target_terms

        dead = [e for e in store.all_active() if e.times_triggered == 0]
        assert dead, "真实数据里应存在从未被计数的动作"
        multi = [e for e in dead if len(split_target_terms(e.target)) > 2]
        assert multi, "存在多工具 target 的死动作，说明归一化修复有意义"
        probes = sorted(split_target_terms(multi[0].target))[0]
        assert store.get_by_target(probes), "多工具 target 现在必须可被命中"

    def test_real_action_can_be_demoted_under_honest_signals(self, tmp_path):
        """旧口径下这些动作恒为 score=1.0 永不降级；诚实信号必须能降级它。"""
        store, fh = _copy_real_state(tmp_path)
        fh.close()
        from collections import Counter

        active = store.all_active()
        cnt = Counter(e.target for e in active)
        # 选一条「target 唯一 + 从未被计数」的真实动作，保证归因不串到别的动作上
        victims = [
            e for e in active
            if e.times_triggered == 0 and cnt[e.target] == 1 and e.status == "active"
        ]
        assert victims, "真实数据里应有 target 唯一且未被计数的动作"
        victim = victims[0]

        for r in range(1, 7):
            store.update_effectiveness(
                [{"tool_name": victim.target, "success": False,
                  "evidence": "error_ledger_failure", "failure_type": "real_probe"}],
                round_no=900 + r,
            )
        after = next(e for e in store.all() if e.action_id == victim.action_id)
        assert after.times_triggered == 5, "降级门槛触发 5 次后停止计数"
        assert after.status == "ineffective"
        assert after.effectiveness_score == 0.0


# ───────────────── 6. 生产消费者：无效黑名单真正流入执行阻断 ─────────────────


class TestIneffectiveBlockingWiring:
    """诚实负信号必须真正进入执行阻断（不只是 prompt 里的一句话）。

    验收纪律：至少一个生产消费者在非合成数据上读到非平凡值。
    ``RSILoopController._ineffective_pairs_blocking`` 直接读
    ``EvolutionStateStore.ineffective_targets`` —— 这里证明它读到的是
    真实被降级的非空集合，而非空转。
    """

    def test_blocking_set_reads_real_demoted_action(self, tmp_path):
        from auto_evolve.engine.rsi_loop import RSILoopController

        store = _store(tmp_path)
        aid = store.record_applied("add_retry_rule", "parse_json", {"a": 1}, "x", 1)
        for r in range(1, 7):
            store.update_effectiveness(
                [{"tool_name": "parse_json", "success": False,
                  "evidence": "error_ledger_failure", "failure_type": "bad_json"}],
                round_no=900 + r,
            )
        assert _evo(store, aid).status == "ineffective", "前置：真实负证据应降级"

        loop = RSILoopController.__new__(RSILoopController)
        loop._evo_state = store
        pairs = loop._ineffective_pairs_blocking()
        assert ("add_retry_rule", "parse_json") in pairs, pairs
        assert len(pairs) >= 1

    def test_blocking_set_empty_when_no_evo_state(self, tmp_path):
        """fail-closed：无 store 时返回空集，绝不抛异常或返回幽灵数据。"""
        from auto_evolve.engine.rsi_loop import RSILoopController

        loop = RSILoopController.__new__(RSILoopController)
        loop._evo_state = None
        assert loop._ineffective_pairs_blocking() == set()

