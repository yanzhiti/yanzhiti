#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M2 引擎回路功能级 e2e 探针。

M1 只验证「应用能启动 + 只读 HTTP 面板」；M2 在其上一层，对自进化引擎的
二阶元自进化回路做功能级端到端驱动（不调模型、不联网、不写仓库跟踪文件）：

  1. 源码快照：前后对比 engine/*.py 与冻结测试，证明探针自身零写入；
  2. 只读自审 run_self_audit：真实仓库上产出结构合法的元发现；
  3. 元发现账本：record_run → 快照 → open_findings（隔离临时目录）；
  4. 元提案回路：build → record → 幂等去重 → 人工 approve → 决策账本落盘；
  5. 元门预检 precheck：宪法文件 M-CONSTITUTION 拒绝（防 wireheading）、
     正常文件放行、近期 evaluated 历史触发 M-RATE-LIMIT wait_sec>0；
  6. 反思提示词注入：full/compact 均注入元发现并带裁判红线；
  7. 能力复用审计 audit_features + reuse_scorecard（记分卡写临时目录）；
  8. 孤儿清扫 dry-run：默认 apply=False 不移动任何文件。

仅依赖 backend/.venv 已装依赖；用法：
    ./.venv/Scripts/python.exe scripts/m2_engine_loop_probe.py
报告写 reports/m2-engine-loop-probe.json；退出码 0 = 全部步骤 PASS。
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

REPORT = BACKEND.parent / "reports" / "m2-engine-loop-probe.json"


def snapshot_sources() -> dict[str, str]:
    """跟踪源码快照（engine 模块 + 冻结测试），证明探针不写源码。"""
    out: dict[str, str] = {}
    targets = [BACKEND / "auto_evolve" / "engine", BACKEND / "tests" / "unit" / "frozen_holdout"]
    for base in targets:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*.py")):
            if "_quarantine" in p.parts or "__pycache__" in p.parts:
                continue
            out[str(p.relative_to(BACKEND))] = f"{p.stat().st_size}:{int(p.stat().st_mtime)}"
    return out


def main() -> int:
    started = time.time()
    steps: dict[str, object] = {}
    ok = True
    problems: list[str] = []
    before = snapshot_sources()
    tmp = Path(tempfile.mkdtemp(prefix="m2-engine-probe-"))
    data_dir = tmp / "data"

    def fail(step: str, msg: str) -> None:
        nonlocal ok
        ok = False
        problems.append(f"{step}: {msg}")

    # ---- 1. 只读自审（真实仓库，无日志 → 仅仓库型检测器）----
    from auto_evolve.engine.self_audit import run_self_audit

    report = run_self_audit(BACKEND, log_lines=[])
    fs = report.findings
    steps["self_audit"] = {
        "run_id": report.run_id,
        "findings": len(fs),
        "rules": sorted({f.rule_id for f in fs}),
        "signals_keys": sorted(report.signals.keys()),
    }
    if not fs:
        fail("self_audit", "真实仓库上未产出任何元发现（预期至少仓库型检测器命中）")
    for f in fs:
        if not getattr(f, "rule_id", "") or not getattr(f, "severity", ""):
            fail("self_audit", f"发现结构非法: {f!r}")
            break

    # ---- 2. 元发现账本 ----
    from auto_evolve.engine.meta_finding_ledger import (
        MetaFindingLedger,
        format_meta_findings_for_prompt,
    )

    ledger = MetaFindingLedger(data_dir)
    rec = ledger.record_run(fs, report.run_id, meta={"probe": "m2"})
    snap = ledger.latest_snapshot()
    opened = ledger.open_findings()
    steps["meta_finding_ledger"] = {
        "recorded": rec.get("total"),
        "snapshot_findings": len(snap.get("findings", [])),
        "open_findings": len(opened),
    }
    if rec.get("total", 0) < len(fs):
        fail("meta_finding_ledger", "record_run 总数小于发现数")
    if len(opened) != len(fs):
        fail("meta_finding_ledger", "open_findings 与发现数不一致")

    first_rule = fs[0].rule_id
    prompt_text = format_meta_findings_for_prompt([f.to_dict() for f in fs[:2]])
    inject_ok = bool(prompt_text) and (first_rule in prompt_text)
    steps["meta_prompt_format"] = {
        "chars": len(prompt_text),
        "has_rule": inject_ok,
        "rule": first_rule,
    }
    if not inject_ok:
        fail("meta_prompt_format", "格式化文本缺少元发现规则 ID")

    # ---- 3. 元提案回路：build → record → 幂等 → approve ----
    from auto_evolve.engine.meta_proposal import (
        MetaProposalStore,
        build_meta_proposals,
    )

    proposals = build_meta_proposals(fs, round_num=1, run_id=report.run_id)
    store = MetaProposalStore(data_dir)
    r1 = store.record(proposals, run_id=report.run_id, round_num=1)
    r2 = store.record(proposals, run_id=report.run_id, round_num=1)
    pending_before = len(store.pending())
    first_id = (r1.get("new_ids") or [None])[0]
    decision = store.decide(first_id, "approved", note="M2 探针人工审批") if first_id else {}
    pending_after = len(store.pending())
    steps["meta_proposals"] = {
        "built": len(proposals),
        "record_new": r1.get("new_count"),
        "rebuild_dedupe": r2.get("new_count"),
        "total": r1.get("total"),
        "pending_before": pending_before,
        "approved_id": first_id,
        "decision": decision.get("decision"),
        "pending_after": pending_after,
    }
    if r1.get("new_count") != len(proposals) or r2.get("new_count") != 0:
        fail("meta_proposals", f"记账/去重异常: {r1.get('new_count')}/{r2.get('new_count')}")
    for p in proposals:
        d = p.to_dict()
        if not d.get("requires_human") or d.get("auto_applicable"):
            fail("meta_proposals", f"{p.proposal_id} 未强制 requires_human=True/auto_applicable=False")
            break
    if not first_id or decision.get("decision") != "approved" or pending_after != pending_before - 1:
        fail("meta_proposals", "审批回路未生效")
    if not (data_dir / "meta_proposal_decisions.jsonl").exists():
        fail("meta_proposals", "决策账本未落盘")

    # ---- 4. 元门预检 ----
    from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate

    hist = tmp / "gate_history.jsonl"
    gate = MetaEvolutionGate(str(tmp), history_path=str(hist))
    r_const = gate.precheck("auto_evolve/engine/meta_evolution_gate.py")
    r_norm = gate.precheck("auto_evolve/engine/skill_extract.py")
    now_ts = time.time()
    hist.write_text(
        json.dumps({"ts": now_ts - 5, "status": "evaluated"}) + "\n", encoding="utf-8"
    )
    r_rate = MetaEvolutionGate(
        str(tmp), history_path=str(hist), min_interval_sec=120
    ).precheck()
    steps["gate_precheck"] = {
        "constitution_rule": r_const.rule_id,
        "constitution_passed": r_const.passed,
        "normal_passed": r_norm.passed,
        "rate_rule": r_rate.rule_id,
        "rate_wait_sec": (r_rate.details or {}).get("wait_sec"),
    }
    if r_const.passed or r_const.rule_id != "M-CONSTITUTION":
        fail("gate_precheck", "宪法文件未被 M-CONSTITUTION 拒绝")
    if not r_norm.passed:
        fail("gate_precheck", f"普通引擎文件被误拒: {r_norm.reason}")
    if r_rate.passed or r_rate.rule_id != "M-RATE-LIMIT" or not (r_rate.details or {}).get("wait_sec"):
        fail("gate_precheck", "近期 evaluated 历史未触发 M-RATE-LIMIT wait_sec")

    # ---- 5. 反思提示词注入（full + compact）----
    from auto_evolve.engine.llm_rsi import (
        _build_reflect_prompt,
        _build_reflect_prompt_compact,
    )

    obs = [{"kind": "probe", "summary": "M2 观测样例", "detail": "注入验证"}]
    meta_dicts = [f.to_dict() for f in fs[:2]]
    p_full = _build_reflect_prompt(obs, meta_findings=meta_dicts)
    try:
        p_compact = _build_reflect_prompt_compact(obs, meta_findings=meta_dicts)
    except TypeError:
        p_compact = ""
    plain = _build_reflect_prompt(obs)
    # 注入判据用具体规则 ID：模板静态文案永远含「元发现」字样，不能作区分
    probe_rule = fs[0].rule_id
    steps["reflect_injection"] = {
        "full_header": "## 系统级元发现" in p_full,
        "full_rule": probe_rule in p_full,
        "compact_rule": bool(p_compact) and probe_rule in p_compact,
        "plain_clean": probe_rule not in plain,
        "redline_full": ("禁止" in p_full and ("fitness" in p_full or "裁判" in p_full)),
        "compact_redline": bool(p_compact) and "禁改保护文件" in p_compact,
    }
    if not (steps["reflect_injection"]["full_header"] and steps["reflect_injection"]["full_rule"]):
        fail("reflect_injection", "full 提示词未注入元发现")
    if not steps["reflect_injection"]["compact_rule"]:
        fail("reflect_injection", "compact 提示词未注入元发现")
    if not steps["reflect_injection"]["plain_clean"]:
        fail("reflect_injection", "无元发现时提示词不应包含具体规则")

    # ---- 6. 能力复用审计 + 记分卡 ----
    from auto_evolve.engine.feature_registry import audit_features, reuse_scorecard

    audit = audit_features()
    card = reuse_scorecard(data_dir=data_dir)
    steps["feature_audit"] = {
        "total": audit.get("total"),
        "consumed": audit.get("consumed"),
        "reuse_ratio": audit.get("reuse_ratio"),
        "quarantine_files": audit.get("quarantine_files"),
        "scorecard_written": (data_dir / "feature_reuse_scorecard.json").exists(),
    }
    if not audit.get("total"):
        fail("feature_audit", "能力总数为 0，审计器失效")
    if not steps["feature_audit"]["scorecard_written"]:
        fail("feature_audit", "记分卡未写入指定目录")

    # ---- 7. 孤儿清扫 dry-run ----
    from auto_evolve.engine.feature_foundry import sweep_orphans

    feat_dir = tmp / "features"
    test_dir = tmp / "evolved_features"
    feat_dir.mkdir(parents=True)
    test_dir.mkdir(parents=True)
    orphan = feat_dir / "feat_m2_orphan_probe.py"
    orphan.write_text('CAPABILITY = {"name": "m2_orphan_probe", "description": "probe"}\n', encoding="utf-8")
    ledger_path = tmp / "foundry.jsonl"
    swept = sweep_orphans(
        feature_dir=feat_dir, test_dir=test_dir, ledger_path=ledger_path, apply=False
    )
    steps["orphan_dryrun"] = {
        "detected": "m2_orphan_probe" in swept,
        "swept": swept[:5],
        "file_moved": not orphan.exists(),
    }
    if not steps["orphan_dryrun"]["detected"]:
        fail("orphan_dryrun", f"dry-run 未检出孤儿能力: {swept}")
    if steps["orphan_dryrun"]["file_moved"]:
        fail("orphan_dryrun", "apply=False 仍移动了文件")

    # ---- 8. 源码零写入 ----
    after = snapshot_sources()
    changed = [k for k in before if before.get(k) != after.get(k)]
    new_files = [k for k in after if k not in before]
    steps["no_source_writes"] = {"changed": changed, "new": new_files}
    if changed or new_files:
        fail("no_source_writes", f"探针期间源码被改动: {changed + new_files}")

    result = {
        "probe": "m2_engine_loop",
        "ok": ok,
        "problems": problems,
        "elapsed_seconds": round(time.time() - started, 2),
        "steps": steps,
    }
    try:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    print(json.dumps({k: result[k] for k in ("probe", "ok", "elapsed_seconds")}, ensure_ascii=False))
    for name, s in steps.items():
        print(f"  {name}: {json.dumps(s, ensure_ascii=False)[:200]}")
    for pr in problems:
        print(f"  FAIL {pr}")
    print(f"report: {REPORT}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
