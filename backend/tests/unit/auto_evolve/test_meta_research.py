# -*- coding: utf-8 -*-
"""元研究闭环（MetaResearch）回归测试。

锁定：
  1. 方法论停滞 / 验证器事后拒绝的确定性判定（正例与反例）；
  2. 研究简报包含可检索、可验收的对照项，且可注入自审结果；
  3. 新规则生成的元提案保持 auto_applicable=False 的安全契约；
  4. 已批准非裁判提案经确定性验证器才 applied，dry_run 不落盘；
  5. 裁判/冻结/宪法类提案永远 human_only。
"""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.engine import meta_research as mr
from auto_evolve.engine import self_audit as sa
from auto_evolve.engine.meta_proposal import build_meta_proposal


def _stagnating_stats() -> tuple[dict[str, int], dict[str, int]]:
    return (
        {"failed": 40, "rollback": 8, "success": 2},
        {"fitness": 22, "M-CONSTITUTION": 15, "dead_code": 7, "M-RATE-LIMIT": 6},
    )


def _healthy_stats() -> tuple[dict[str, int], dict[str, int]]:
    return (
        {"success": 25, "failed": 2},
        {"fitness": 1, "M-RATE-LIMIT": 1},
    )


def test_compute_throughput() -> None:
    by_outcome, by_rule = _stagnating_stats()
    m = mr.compute_throughput(by_outcome, by_rule)
    assert m["attempts_total"] == 50
    assert m["success"] == 2
    assert m["success_rate"] == 0.04
    assert m["posthoc_rejects"] == 44
    assert m["transient_rejects"] == 6
    assert m["distinct_reject_rules"] == 4


def test_detect_methodology_gap_positive_and_negative() -> None:
    by_outcome, by_rule = _stagnating_stats()
    findings = mr.detect_methodology_gap(by_outcome, by_rule)
    rules = {f.rule_id for f in findings}
    assert "A-METHODOLOGY-STAGNATION" in rules
    assert "A-VERIFIER-POSTHOC-DOMINANCE" in rules
    stag = next(f for f in findings if f.rule_id == "A-METHODOLOGY-STAGNATION")
    questions = stag.evidence["research_questions"]
    assert questions and all(
        q.get("check") and q.get("acceptance") and q.get("search_terms")
        for q in questions
    )
    assert mr.detect_methodology_gap(*_healthy_stats()) == []


def test_research_brief_and_markdown(tmp_path: Path) -> None:
    findings = mr.detect_methodology_gap(*_stagnating_stats())
    brief = mr.build_research_brief(findings)
    assert "A-METHODOLOGY-STAGNATION" in brief["triggering_rules"]
    assert len(brief["research_questions"]) == 4
    assert "verifier_first_rlvr" in brief["playbook_ids"]
    saved = mr.record_research_brief(tmp_path, type("R", (), {"findings": findings})())
    assert saved["research_questions"] == brief["research_questions"]
    assert (tmp_path / "meta_research_brief.json").is_file()
    md = mr.render_brief_markdown(saved)
    assert "verifier_first_rlvr" in md
    assert "触发规则：无" in mr.render_brief_markdown({"triggering_rules": []})


def test_new_rules_produce_verifiable_proposals_without_auto_apply() -> None:
    findings = mr.detect_methodology_gap(*_stagnating_stats())
    for f in findings:
        p = build_meta_proposal(f, round_num=865)
        assert p.auto_applicable is False
        assert p.requires_human is True
        assert p.acceptance
        assert p.proposed_actions
        assert mr.classify_execution_mode(p.to_dict()) == "human_only"


def test_classify_execution_mode_and_apply_verified(tmp_path: Path) -> None:
    backend = tmp_path / "backend"
    engine = backend / "auto_evolve" / "engine"
    engine.mkdir(parents=True)
    # 复制真实引擎相关文件到临时 backend，避免测试触碰生产代码
    import shutil
    src = Path(__file__).resolve().parents[3] / "auto_evolve" / "engine"
    for name in ("target_localization.py", "meta_evolution_gate.py", "rsi_loop.py"):
        shutil.copy2(src / name, engine / name)

    proposals = [
        {"proposal_id": "p-target", "kind": "target_filter", "status": "approved"},
        {"proposal_id": "p-gate", "kind": "gate_precheck", "status": "approved"},
        {"proposal_id": "p-judge", "kind": "verifier_expansion", "status": "approved"},
        {"proposal_id": "p-pending", "kind": "target_filter", "status": "pending"},
    ]
    assert mr.classify_execution_mode(proposals[0]) == "verified_auto"
    assert mr.classify_execution_mode(proposals[2]) == "human_only"

    res = mr.apply_approved_verified(proposals, backend_root=backend, dry_run=True)
    assert res["dry_run"] is True
    assert res["verified_count"] >= 2
    by_id = {r["proposal_id"]: r for r in res["results"]}
    assert by_id["p-target"]["applied"] is True
    assert by_id["p-gate"]["applied"] is True
    assert by_id["p-judge"]["applied"] is False
    assert "human_only" in by_id["p-judge"]["reason"]
    assert by_id["p-pending"]["applied"] is False


def test_self_audit_integrates_methodology_detector(tmp_path: Path) -> None:
    log = tmp_path / "daemon.log"
    lines = [
        "10:00:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: auto_evolve/engine/a.py → "
        "源码进化失败: auto_evolve/engine/a.py → 真fitness 裁决拒绝: 回归失败",
    ] * 30
    lines.append(
        "10:30:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: auto_evolve/engine/b.py → "
        "源码进化失败: auto_evolve/engine/b.py → 宪法守卫：禁止修改RSI宪法文件 auto_evolve/engine/b.py"
    )
    lines.append(
        "10:31:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: auto_evolve/engine/c.py → "
        "源码进化成功: auto_evolve/engine/c.py (安全等级=yellow, 耗时=1ms)"
    )
    log.write_text("\n".join(lines), encoding="utf-8")
    report = sa.run_self_audit(tmp_path, log_path=log)
    rules = {f.rule_id for f in report.findings}
    assert "A-METHODOLOGY-STAGNATION" in rules
    assert "A-VERIFIER-POSTHOC-DOMINANCE" in rules
    assert report.signals["throughput"]["attempts_total"] == 32
    assert report.signals["detector_errors"].get("methodology_gap") is None
    # 简报可序列化
    brief = mr.build_research_brief(report.findings)
    assert json.dumps(brief, ensure_ascii=False)


def test_repeated_since_marker_does_not_blind_self_audit(tmp_path: Path) -> None:
    """daemon 续跑标记重复出现时，first + max_log_lines 不得把窗口截成几行。"""
    tag = "AgentSourceEvolutionExecutor + EvolutionStateStore injected"
    lines = [tag]
    for i in range(40):
        lines.append(
            f"10:{i:02d}:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: "
            "auto_evolve/engine/a.py → 源码进化失败: auto_evolve/engine/a.py → "
            "真fitness 裁决拒绝: 回归失败"
        )
        if i % 10 == 9:
            lines.append(tag)
    lines.append(
        "10:58:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: auto_evolve/engine/b.py → "
        "源码进化失败: auto_evolve/engine/b.py → 宪法守卫：禁止修改RSI宪法文件 auto_evolve/engine/b.py"
    )
    lines.append(
        "10:59:00 [yzt.engine.llm_rsi] INFO: 自改进(外科式)落地: auto_evolve/engine/c.py → "
        "源码进化成功: auto_evolve/engine/c.py (安全等级=yellow, 耗时=1ms)"
    )
    log = tmp_path / "daemon.log"
    log.write_text("\n".join(lines), encoding="utf-8")
    blind = sa.run_self_audit(tmp_path, log_path=log, since=tag, since_occurrence="last")
    repaired = sa.run_self_audit(
        tmp_path, log_path=log, since=tag, since_occurrence="first", max_log_lines=40000,
    )
    assert blind.signals["throughput"]["attempts_total"] == 2
    assert repaired.signals["throughput"]["attempts_total"] == 42
    assert "A-VERIFIER-POSTHOC-DOMINANCE" in {f.rule_id for f in repaired.findings}
    assert mr.build_research_brief(repaired.findings)["research_questions"]
