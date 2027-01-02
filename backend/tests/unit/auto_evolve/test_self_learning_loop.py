# -*- coding: utf-8 -*-
"""自学习闭环回归测试（2027-01-02）。

锁定四件事：
  1. 二阶自审不再对 Phase 2/3 失明（解析主循环 phase / 反思秒数 / 快筛 / 观测停滞）；
  2. 反思空烧、观测停滞、门禁振荡的确定性判定（含反例）；
  3. 外部检索证据 → 带出处经验账本 → 本地验收器 → A-LEARNED-GAP 元发现；
  4. 反思前置短路：相同输入不重复烧 LLM，输入/元发现/门禁变化后重新反思。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from auto_evolve.engine import meta_research as mr
from auto_evolve.engine import self_audit as sa
from auto_evolve.engine.rsi_loop import RSILoopController


def _loop_log(rounds: int = 30) -> list[str]:
    lines: list[str] = []
    for i in range(1, rounds + 1):
        lines.append(f"10:{i:02d}:00 [yzt.engine.rsi_loop] INFO: observe[0.1s] Step1 完成: 32 条观测")
        lines.append(f"10:{i:02d}:01 [yzt.engine.rsi_loop] INFO: reflect[50.0s] LLM反思完成: 3 条弱点")
        if i % 2 == 0:
            lines.append(
                f"10:{i:02d}:02 [yzt.engine.rsi_loop] INFO: "
                f"[目标快筛] round={i} 短路 3 条无 .py 落地路径候选: ['send_email']"
            )
        if i % 2 == 0:
            lines.append(
                f"10:{i:02d}:03 [yzt.engine.gate_governor] INFO: [GateGovernor] 自适应门限: "
                "{'cc_tolerance': 6.0, 'cc_ratio': 2.5, 'arch_max_cc': 14.0, "
                "'max_diff_lines': 300.0, 'min_interval_sec': 120.0, 'max_per_day': 48.0, "
                "'progressive_max_per_day': 2.0} (零采纳=1)"
            )
        else:
            lines.append(
                f"10:{i:02d}:03 [yzt.engine.gate_governor] INFO: [GateGovernor] 自适应门限: "
                "{'cc_tolerance': 5.0, 'cc_ratio': 2.25, 'arch_max_cc': 13.0, "
                "'max_diff_lines': 300.0, 'min_interval_sec': 120.0, 'max_per_day': 48.0, "
                "'progressive_max_per_day': 2.0} (零采纳=1)"
            )
        phase = "skipped_no_proposals" if i % 2 == 0 else "completed"
        lines.append(
            f"10:{i:02d}:04 [yzt.engine.rsi_loop] INFO: "
            f"RSI 循环第 {i} 轮结束: phase={phase} adopted=0 improvement=0.0000"
        )
    return lines


def test_parse_loop_events_captures_phase23_blindspot() -> None:
    stats = sa.parse_loop_events(_loop_log(30))
    assert stats["rounds"] == 30
    assert stats["skipped_no_proposals"] == 15
    assert stats["quickscreen_rounds"] == 15
    assert stats["quickscreen_proposals"] == 45
    assert stats["reflect_seconds_total"] == 1500.0
    assert stats["wasted_reflect_seconds"] == 750.0
    assert stats["max_identical_observation_streak"] == 30
    assert stats["distinct_observation_signatures"] == 1
    assert stats["gate_threshold_changes"] == 29
    assert stats["gate_relaxations"] >= 10


def test_detect_loop_waste_positive_and_negative() -> None:
    stats = sa.parse_loop_events(_loop_log(30))
    rules = {f.rule_id for f in mr.detect_loop_waste(stats)}
    assert "A-REFLECTION-BLIND-WASTE" in rules
    assert "A-OBSERVATION-STALENESS" in rules
    assert "A-GATE-ADAPTATION-LOOP" in rules
    healthy = {
        "rounds": 30, "skipped_no_proposals": 1, "wasted_reflect_seconds": 10.0,
        "max_identical_observation_streak": 1, "gate_relaxations": 0,
        "gate_threshold_changes": 0,
    }
    assert mr.detect_loop_waste(healthy) == []
    # 轮数不足时保守不触发
    assert mr.detect_loop_waste({**stats, "rounds": 5}) == []


def test_self_audit_includes_loop_waste_on_real_production_log() -> None:
    prod = Path(__file__).resolve().parents[3] / "auto_evolve" / "engine" / "data" / "rsi_daemon_runtime.log"
    if not prod.is_file():
        return
    report = sa.run_self_audit(
        Path(__file__).resolve().parents[3],
        log_path=prod,
        max_log_lines=40000,
    )
    rules = {f.rule_id for f in report.findings}
    assert "A-REFLECTION-BLIND-WASTE" in rules
    assert "A-OBSERVATION-STALENESS" in rules
    assert report.signals["loop"]["skipped_no_proposals"] > 10
    assert report.signals["detector_errors"] == {}
    brief = mr.build_research_brief(report.findings)
    assert any(q["id"] == "verifier_first_rlvr" for q in brief["research_questions"])


_FAKE_RESULTS = [
    {
        "title": "Cascade evaluation for early feasibility gating in self-evolving coding agents",
        "url": "https://arxiv.org/abs/2506.13131",
        "snippet": "Multi-stage cascade evaluation and precheck screen out infeasible programs early.",
    }
]


def test_external_study_ingests_provenance_and_detects_local_gap(tmp_path: Path) -> None:
    question = {
        "id": "verifier_first_rlvr",
        "check": "precheck before reflection",
        "acceptance": "wasted reflection seconds drop",
        "search_terms": "cascade feasibility precheck OpenEvolve",
    }
    lessons = mr.extract_lessons_from_research(question, _FAKE_RESULTS)
    assert len(lessons) == 1
    lesson = lessons[0]
    assert lesson["check_id"] == "pre_reflection_gate"
    assert lesson["sources"][0]["url"].startswith("https://")
    assert lesson["verified"] is False
    assert mr.extract_lessons_from_research(question, [{"title": "irrelevant", "url": "x"}]) == []

    store = mr.ExternalLessonStore(tmp_path / "data")
    assert store.ingest(lessons)["added"] == 1
    assert store.ingest(lessons)["added"] == 0  # 幂等去重

    # 用临时 backend（不含 rsi_loop 前置短路）复核 → 产出带出处的元发现
    fake_backend = tmp_path / "backend"
    (fake_backend / "auto_evolve" / "engine").mkdir(parents=True)
    (fake_backend / "auto_evolve" / "engine" / "rsi_loop.py").write_text(
        "def _reflect(self, observations): pass\n", encoding="utf-8"
    )
    audit = mr.audit_lessons(store.load(), backend_root=fake_backend)
    assert audit["passed"] == 0
    assert audit["findings"][0].rule_id == "A-LEARNED-GAP-PRE-REFLECTION-GATE"
    assert audit["findings"][0].evidence["sources"]

    # 真实 backend 已有前置短路 → 复核通过、不再产出该缺口
    real_backend = Path(__file__).resolve().parents[3]
    audit_real = mr.audit_lessons(store.load(), backend_root=real_backend)
    assert audit_real["passed"] == 1
    assert audit_real["findings"] == []


def test_study_brief_with_injected_research_fn(tmp_path: Path) -> None:
    brief = {
        "research_questions": [
            {
                "id": "verifier_first_rlvr",
                "check": "cascade precheck",
                "acceptance": "less waste",
                "search_terms": "cascade feasibility",
            }
        ]
    }
    res = mr.study_brief(
        brief, data_dir=tmp_path, research_fn=lambda _q: _FAKE_RESULTS,
        backend_root=tmp_path,
    )
    assert res["queried"] == 1
    assert res["lessons_added"] == 1
    assert res["lessons_total"] == 1
    assert (tmp_path / "research_lessons.jsonl").is_file()


def test_reflection_precheck_skips_stale_input(monkeypatch) -> None:
    dummy = SimpleNamespace()
    obs = [{"source": "feedback", "tool": "fetch_webpage", "kind": "D1"}]
    fn = RSILoopController._reflection_precheck
    monkeypatch.delenv("YZT_REFLECT_STALE_SKIP", raising=False)
    assert fn(dummy, obs, 1) is False
    assert fn(dummy, obs, 2) is True  # 同指纹 → 短路，不烧 LLM
    assert fn(dummy, obs + [{"source": "error_ledger"}], 3) is False  # 新观测 → 重新反思
    assert fn(dummy, obs + [{"source": "error_ledger"}], 4) is True
    monkeypatch.setenv("YZT_REFLECT_STALE_SKIP", "0")
    assert fn(dummy, obs + [{"source": "error_ledger"}], 5) is False  # 开关可禁用
    monkeypatch.delenv("YZT_REFLECT_STALE_SKIP", raising=False)


def test_reflection_precheck_shortcuts_when_no_modifiable_target(monkeypatch) -> None:
    import auto_evolve.engine.llm_rsi as lr
    monkeypatch.setattr(lr, "_self_modifiable_files_for_prompt", lambda: [])
    dummy = SimpleNamespace()
    assert RSILoopController._reflection_precheck(dummy, [{"a": 1}], 1) is True
