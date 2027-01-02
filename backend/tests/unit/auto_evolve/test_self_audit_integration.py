# -*- coding: utf-8 -*-
"""二阶自审接入回归测试：元提案、反思注入、daemon 周期钩子。

锁定：
  1. 检测器规则 → 元提案模板字段齐全，且永不自动应用（requires_human=True）；
  2. 元提案账本按 proposal_id 去重，人工审批只改状态、不改代码；
  3. 元发现可按严重度格式化为提示词并注入反思 prompt（含裁判红线边界）；
  4. LlmRsiAdapter.reflect 会读取账本并把元发现传给 prompt；
  5. run_self_audit 的 since_occurrence="last" 取最近一次窗口；
  6. rsi_loop 的周期自审钩子：调度/同步/禁用/busy/异常隔离/落盘。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from auto_evolve.engine import meta_finding_ledger as mfl
from auto_evolve.engine import self_audit as sa
from auto_evolve.engine.meta_finding_ledger import (
    MetaFinding,
    MetaFindingLedger,
    format_meta_findings_for_prompt,
    load_open_meta_findings,
)
from auto_evolve.engine.meta_proposal import (
    MetaProposal,
    MetaProposalStore,
    build_meta_proposal,
    build_meta_proposals,
)
from auto_evolve.engine.rsi_loop import RSILoopController


def _finding(rule_id: str, **kw) -> MetaFinding:
    defaults = {
        "A-FROZEN-UNDERPOWERED": {
            "title": "frozen 复核集规模不足",
            "evidence": {
                "frozen_files": 1,
                "frozen_test_functions": 13,
                "required_files": 5,
                "required_contracts": 50,
            },
            "targets": ["backend/tests/unit/frozen_holdout"],
            "requires_human": True,
        },
        "A-TRANSIENT-GATE-WASTE": {
            "title": "瞬态门拒绝 5/20",
            "evidence": {
                "attempts": 20,
                "transient_rejects": 5,
                "ratio": 0.25,
                "by_rule": {"M-RATE-LIMIT": 5},
            },
            "targets": ["backend/auto_evolve/engine/llm_rsi.py"],
            "requires_human": True,
        },
        "A-PROTECTED-TARGET-WASTE": {
            "title": "保护目标被反复选中",
            "evidence": {
                "attempts": 20,
                "protected_rejects": 6,
                "ratio": 0.3,
                "top_targets": [{"target": "meta_evolution_gate.py", "count": 6}],
            },
            "targets": ["backend/auto_evolve/engine/target_localization.py"],
        },
        "A-UNTESTED-CRITICAL-PATH": {
            "title": "关键路径测试空白",
            "evidence": {
                "offending_modules": ["fitness_judge.py", "feature_foundry.py"],
                "modules": {"fitness_judge.py": {"untested": 9}},
            },
            "targets": ["backend/auto_evolve/engine/fitness_judge.py"],
        },
        "A-UNCONSUMED-CAPABILITIES": {
            "title": "结晶能力无人消费",
            "evidence": {
                "features": 64,
                "consumed_in_engine": 1,
                "consumed_ratio": 0.016,
                "untested_features": 12,
            },
            "targets": ["backend/auto_evolve/engine/features"],
        },
        "A-QUARANTINE-PILEUP": {
            "title": "隔离区堆积 2254 文件",
            "evidence": {"quarantine_files": 2254, "quarantine_tests": 20},
            "targets": ["backend/auto_evolve/engine/feature_foundry.py"],
        },
    }
    base = dict(defaults.get(rule_id, {"title": rule_id, "evidence": {}, "targets": []}))
    base.update(kw)
    base.setdefault("suggested_fix", "按建议修复")
    sev = base.pop("severity", "high")
    return MetaFinding(rule_id=rule_id, severity=sev, **base)


class TestMetaProposal:
    @pytest.mark.parametrize(
        "rule_id,kind",
        [
            ("A-FROZEN-UNDERPOWERED", "verifier_expansion"),
            ("A-TRANSIENT-GATE-WASTE", "gate_precheck"),
            ("A-PROTECTED-TARGET-WASTE", "target_filter"),
            ("A-UNTESTED-CRITICAL-PATH", "test_coverage"),
            ("A-UNCONSUMED-CAPABILITIES", "capability_consumer"),
            ("A-QUARANTINE-PILEUP", "quarantine_policy"),
            ("A-UNKNOWN-RULE", "generic"),
        ],
    )
    def test_templates_cover_rules_and_never_auto_apply(self, rule_id, kind):
        f = _finding(rule_id)
        p = build_meta_proposal(f, round_num=7, run_id="run-1")
        assert p.kind == kind
        assert p.requires_human is True
        assert p.auto_applicable is False
        assert p.status == "pending"
        assert p.proposed_actions and all(a.get("step") and a.get("detail") for a in p.proposed_actions)
        assert p.acceptance
        assert p.round == 7 and p.run_id == "run-1"
        assert p.proposal_id.startswith("mp-")
        assert p.finding_id == f.finding_id

    def test_build_dedupes_by_rule_and_sorts_severity(self):
        findings = [
            _finding("A-UNCONSUMED-CAPABILITIES", severity="high"),
            _finding("A-FROZEN-UNDERPOWERED", severity="high"),
            _finding("A-FROZEN-UNDERPOWERED", severity="medium"),
            _finding("A-PROTECTED-TARGET-WASTE", severity="medium"),
        ]
        props = build_meta_proposals(findings, round_num=3, run_id="r")
        rules = [p.rule_id for p in props]
        assert rules == [
            "A-FROZEN-UNDERPOWERED",
            "A-UNCONSUMED-CAPABILITIES",
            "A-PROTECTED-TARGET-WASTE",
        ]

    def test_proposal_ids_stable(self):
        f = _finding("A-FROZEN-UNDERPOWERED")
        a = build_meta_proposal(f)
        b = build_meta_proposal(f)
        assert a.proposal_id == b.proposal_id


class TestMetaProposalStore:
    def test_record_dedupes_and_decision_only_changes_status(self, tmp_path):
        store = MetaProposalStore(tmp_path)
        props = build_meta_proposals(
            [_finding("A-FROZEN-UNDERPOWERED"), _finding("A-TRANSIENT-GATE-WASTE")],
            round_num=1, run_id="r1",
        )
        res = store.record(props, run_id="r1", round_num=1)
        assert res["new_count"] == 2 and res["total"] == 2
        # 重放同一批不重复落盘
        res2 = store.record(props, run_id="r2", round_num=2)
        assert res2["new_count"] == 0 and res2["total"] == 2
        assert len(store.pending()) == 2
        assert len(store.ledger_path.read_text(encoding="utf-8").splitlines()) == 2

        pid0 = props[0].proposal_id
        dec = store.decide(pid0, "approved", note="人工复核通过")
        assert dec["decision"] == "approved" and dec["applied"] is False
        all_p = {p["proposal_id"]: p for p in store.all_proposals()}
        assert all_p[pid0]["status"] == "approved"
        assert all_p[pid0]["decision_note"] == "人工复核通过"
        assert len(store.pending()) == 1
        snap = json.loads(store.latest_path.read_text(encoding="utf-8"))
        assert snap["approved"] == 1 and snap["pending"] == 1

        with pytest.raises(ValueError):
            store.decide(props[1].proposal_id, "maybe")
        with pytest.raises(KeyError):
            store.decide("mp-nonexistent", "approved")

    def test_store_tolerates_bad_jsonl(self, tmp_path):
        store = MetaProposalStore(tmp_path)
        store.ledger_path.write_text("{bad json}\n\n", encoding="utf-8")
        assert store.all_proposals() == []

    def test_cli_generate_and_list(self, tmp_path, capsys):
        # 先放一条元发现快照，再用 CLI 生成提案
        ledger = MetaFindingLedger(tmp_path)
        ledger.record_run([_finding("A-FROZEN-UNDERPOWERED")], "run-cli")
        from auto_evolve.engine import meta_proposal as mp

        assert mp.main(["--data-dir", str(tmp_path), "--generate", "--list"]) == 0
        out = capsys.readouterr().out
        assert "[generate] new=1" in out
        assert "A-FROZEN-UNDERPOWERED" in out
        assert len(MetaProposalStore(tmp_path).pending()) == 1


class TestMetaFindingPrompt:
    def test_load_and_format_sorted_and_truncated(self, tmp_path):
        ledger = MetaFindingLedger(tmp_path)
        ledger.record_run(
            [
                _finding("A-QUARANTINE-PILEUP", severity="medium"),
                _finding("A-FROZEN-UNDERPOWERED", severity="high"),
                _finding("A-TRANSIENT-GATE-WASTE", severity="medium"),
            ],
            "r1",
        )
        items = load_open_meta_findings(tmp_path, max_items=2)
        assert [i["rule_id"] for i in items] == [
            "A-FROZEN-UNDERPOWERED",
            "A-QUARANTINE-PILEUP",
        ]
        text = format_meta_findings_for_prompt(items)
        assert "A-FROZEN-UNDERPOWERED" in text and "建议:" in text
        assert format_meta_findings_for_prompt([]) == ""
        assert load_open_meta_findings(tmp_path / "missing") == []

    def test_load_open_defaults_to_engine_config_dir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "auto_evolve.engine.config.engine_config",
            lambda: SimpleNamespace(data_dir=str(tmp_path)),
        )
        MetaFindingLedger(tmp_path).record_run(
            [_finding("A-FROZEN-UNDERPOWERED")], "r-cfg"
        )
        items = load_open_meta_findings()
        assert len(items) == 1 and items[0]["rule_id"] == "A-FROZEN-UNDERPOWERED"


class TestReflectPromptInjection:
    OBS = [{"source": "feedback", "kind": "negative_feedback", "tool": "x", "error": "e"}]

    def test_reflect_prompt_injects_meta_and_redline(self):
        from auto_evolve.engine.llm_rsi import _build_reflect_prompt

        meta = [{"rule_id": "A-FROZEN-UNDERPOWERED", "severity": "high",
                 "title": "frozen 复核集规模不足", "targets": ["frozen_holdout"],
                 "suggested_fix": "扩到 50 条契约"}]
        plain = _build_reflect_prompt(self.OBS)
        assert "## 系统级元发现" not in plain
        injected = _build_reflect_prompt(self.OBS, meta_findings=meta)
        assert "## 系统级元发现" in injected
        assert "A-FROZEN-UNDERPOWERED" in injected
        assert "禁止针对受保护文件" in injected
        assert "frozen_holdout" in injected

    def test_compact_prompt_injects_short_meta(self):
        from auto_evolve.engine.llm_rsi import _build_reflect_prompt_compact

        meta = [{"rule_id": "A-TRANSIENT-GATE-WASTE", "severity": "high",
                 "title": "瞬态门拒绝过多", "suggested_fix": "加预检"}]
        plain = _build_reflect_prompt_compact(self.OBS)
        assert "元发现" not in plain
        injected = _build_reflect_prompt_compact(self.OBS, meta_findings=meta)
        assert "A-TRANSIENT-GATE-WASTE" in injected
        assert "禁改保护文件" in injected

    def test_reflect_loads_meta_findings_into_prompt(self, monkeypatch):
        from auto_evolve.engine import llm_rsi

        captured = {}

        class FakeLLM:
            def chat(self, messages, **kwargs):
                captured["prompt"] = messages[-1]["content"]
                return "[]"

        adapter = llm_rsi.LlmRsiAdapter(FakeLLM())
        monkeypatch.setattr(adapter, "_check_llm", lambda: True)
        monkeypatch.setattr(
            adapter, "_ensure_profile",
            lambda: SimpleNamespace(
                prompt_style="full", max_observation_chars=4000,
                max_reflect_tokens=300, use_grammar=False,
                grammar_supported=False, parser_strategy="strict",
            ),
        )
        adapter._parser_pipeline = None
        monkeypatch.setattr(
            mfl, "load_open_meta_findings",
            lambda *a, **k: [{"rule_id": "A-UNCONSUMED-CAPABILITIES", "severity": "high",
                              "title": "能力无人消费", "suggested_fix": "加 consumer"}],
        )
        monkeypatch.setattr(
            llm_rsi, "load_open_meta_findings",
            lambda *a, **k: [{"rule_id": "A-UNCONSUMED-CAPABILITIES", "severity": "high",
                              "title": "能力无人消费", "suggested_fix": "加 consumer"}],
            raising=False,
        )
        res = adapter.reflect(self.OBS)
        assert res == []
        assert "A-UNCONSUMED-CAPABILITIES" in captured["prompt"]
        assert "系统级元发现" in captured["prompt"]


class TestSelfAuditSinceOccurrence:
    def test_last_picks_latest_marker_block(self, tmp_path):
        log = tmp_path / "d.log"
        lines = [
            "10:00:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: a.py → 门禁拒绝(M-RATE-LIMIT)",
            "10:00:01 RSI 循环启动",
            "10:00:02 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: b.py → 门禁拒绝(M-RATE-LIMIT)",
            "11:00:01 RSI 循环启动",
            "11:00:02 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: c.py → 源码进化成功",
        ]
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        first = sa.run_self_audit(tmp_path, log_path=log, since="RSI 循环启动")
        last = sa.run_self_audit(
            tmp_path, log_path=log, since="RSI 循环启动", since_occurrence="last",
        )
        assert first.signals["attempts"]["total"] == 2
        assert last.signals["attempts"]["total"] == 1
        assert last.signals["log"]["since_found"] is True

    def test_cli_records_proposals(self, tmp_path, capsys):
        data_dir = tmp_path / "meta"
        rc = sa.main(["--backend-root", str(tmp_path / "empty"), "--data-dir", str(data_dir)])
        assert rc == 0
        out = capsys.readouterr().out
        assert "[proposals] new=" in out
        store = MetaProposalStore(data_dir)
        assert len(store.pending()) >= 1


class TestSelfAuditHook:
    def _loop(self):
        return object.__new__(RSILoopController)

    def test_schedule_sync_disable_and_busy(self, monkeypatch):
        calls = []
        loop = self._loop()
        monkeypatch.setattr(
            loop, "_run_self_audit",
            lambda rn: (calls.append(rn) or {"finding_count": 2, "proposals_new": 1}),
        )
        monkeypatch.setenv("YZT_SELF_AUDIT_EVERY", "2")
        monkeypatch.setenv("YZT_SELF_AUDIT_SYNC", "1")
        assert loop._maybe_trigger_self_audit(1) is None
        r2 = loop._maybe_trigger_self_audit(2)
        assert r2["triggered"] is True and r2["sync"] is True
        assert r2["finding_count"] == 2 and r2["proposals_new"] == 1
        assert loop._maybe_trigger_self_audit(3) is None
        loop._maybe_trigger_self_audit(4)
        assert calls == [2, 4]

        # busy 防重入
        loop._self_audit_busy = True
        busy = loop._maybe_trigger_self_audit(2)
        assert busy["triggered"] is False and busy["reason"] == "already_running"
        loop._self_audit_busy = False

        # 0 禁用
        monkeypatch.setenv("YZT_SELF_AUDIT_EVERY", "0")
        assert loop._maybe_trigger_self_audit(2) is None

    def test_run_self_audit_writes_ledger_and_proposals(self, tmp_path, monkeypatch):
        data_dir = tmp_path / "meta"
        monkeypatch.setenv("YZT_SELF_AUDIT_DATA_DIR", str(data_dir))
        monkeypatch.setenv("YZT_SELF_AUDIT_BACKEND_ROOT", str(tmp_path / "backend"))
        monkeypatch.setenv("YZT_SELF_AUDIT_LOG", str(tmp_path / "runtime.log"))
        report = sa.AuditReport(
            run_id="audit-77", generated_at="2027-01-02T14:00:00+08:00",
            backend_root=str(tmp_path / "backend"),
            findings=[_finding("A-FROZEN-UNDERPOWERED")],
            signals={"log": {"lines_used": 1}, "detector_errors": {}},
        )
        called = {}

        def fake_run(root, **kwargs):
            called["root"] = str(root)
            called.update(kwargs)
            return report

        monkeypatch.setattr(sa, "run_self_audit", fake_run)
        loop = self._loop()
        summary = loop._run_self_audit(77)
        # 修复：续跑标记重复出现，"last" 会把观测窗口截成几行导致二阶自审失明
        assert called["since_occurrence"] == "first"
        assert called["max_log_lines"] == 40000
        assert summary["finding_count"] == 1
        assert summary["rules"] == ["A-FROZEN-UNDERPOWERED"]
        assert summary["new_findings"] == 1
        assert summary["proposals_new"] == 1
        assert loop._last_self_audit == summary
        # 元发现账本与元提案均已落盘
        assert MetaFindingLedger(data_dir).open_findings()
        pending = MetaProposalStore(data_dir).pending()
        assert len(pending) == 1
        assert pending[0]["rule_id"] == "A-FROZEN-UNDERPOWERED"
        assert pending[0]["requires_human"] is True
        assert pending[0]["auto_applicable"] is False

    def test_run_self_audit_exception_isolated(self, monkeypatch):
        monkeypatch.setenv("YZT_SELF_AUDIT_DATA_DIR", "/tmp/does-not-matter-meta")
        monkeypatch.setenv("YZT_SELF_AUDIT_BACKEND_ROOT", "/tmp/nope-backend")
        monkeypatch.setenv("YZT_SELF_AUDIT_LOG", "/tmp/nope.log")

        def boom(*a, **k):
            raise RuntimeError("scan exploded")

        monkeypatch.setattr(sa, "run_self_audit", boom)
        loop = self._loop()
        assert loop._run_self_audit(5) is None
        assert "scan exploded" in loop._last_self_audit["error"]
