# -*- coding: utf-8 -*-
"""二阶自审（SelfAudit）+ 元发现账本（MetaFindingLedger）回归测试。

锁定：
  1. daemon 日志只解析 llm_rsi 落地行，不重复计数；
  2. 5 类检测器在合成样本上按阈值触发/不触发；
  3. 元发现账本同 finding_id 去重、坏行容错、最新快照完整；
  4. 端到端 run_self_audit 支持 since 过滤，报告可 JSON/Markdown 序列化；
  5. CLI 写出报告并落账本。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.engine import self_audit as sa
from auto_evolve.engine.meta_finding_ledger import MetaFinding, MetaFindingLedger


# ---------------------------------------------------------------------------
# 合成日志 / 临时仓库辅助
# ---------------------------------------------------------------------------


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _attempt(ts: str, target: str, msg: str, logger: str = "yzt.engine.llm_rsi") -> str:
    return f"{ts} [{logger}] INFO: 自改进(外科式)落地: {target} → {msg}"


def _ok_line(ts: str, target: str) -> str:
    return _attempt(ts, target, f"源码进化成功: {target} (安全等级=yellow, 耗时=1ms)")


def _rate_line(ts: str, target: str) -> str:
    return _attempt(
        ts,
        target,
        f"源码进化失败: {target} → 元进化门[M-RATE-LIMIT]: 距上次引擎修改 40s < 120s，需等待 79s",
    )


def _const_line(ts: str, target: str) -> str:
    return _attempt(
        ts,
        target,
        f"源码进化失败: {target} → 宪法守卫：禁止修改RSI宪法文件 {target}",
    )


def _rollback_line(ts: str, target: str) -> str:
    return _attempt(
        ts,
        target,
        f"源码进化失败已回滚: {target} → 真fitness 裁决拒绝: 本次改动引入 1 个新失败",
    )


def _frozen_line(ts: str, verdict: str = "NEUTRAL", cov: int = 13) -> str:
    return (
        f"{ts} [yzt.engine.source_evolution] INFO: [SourceEvolution] 门5.9 "
        f"真fitness[frozen 复核]: {verdict}（在本次覆盖的 {cov} 个用例内："
        f"新失败 0，修复 0 个；另有 1 个基线失败用例本次未覆盖（未判定），156.3s）"
    )


def _make_frozen(backend: Path, files: int = 1, tests_per_file: int = 2) -> None:
    d = backend / "tests" / "unit" / "frozen_holdout"
    for fi in range(files):
        body = []
        for ti in range(tests_per_file):
            body.append(f"def test_f{fi}_{ti}():\n    assert True\n")
        _write(d / f"test_frozen_{fi}.py", "\n".join(body))


def _make_critical_module(
    backend: Path, module: str = "critical.py", funcs: int = 6, tested: int = 1
) -> None:
    lines = [f"def fn_{i}():\n    return {i}\n" for i in range(funcs)]
    _write(backend / "auto_evolve" / "engine" / module, "\n".join(lines))
    refs = "\n".join(f"def test_fn_{i}():\n    assert fn_{i}\n" for i in range(tested))
    _write(backend / "tests" / "unit" / "auto_evolve" / "test_critical.py", refs + "\n")


def _make_features(
    backend: Path, count: int = 12, quarantine_files: int = 3, runner_refs: int = 0
) -> None:
    feat_dir = backend / "auto_evolve" / "engine" / "features"
    for i in range(count):
        _write(feat_dir / f"feat_sample_{i}.py", f"VALUE = {i}\n")
    runner = "\n".join(
        f"from .features.feat_sample_{i} import VALUE as V{i}" for i in range(runner_refs)
    )
    _write(backend / "auto_evolve" / "engine" / "runner.py", runner + "\n")
    for i in range(quarantine_files):
        _write(feat_dir / "_quarantine" / f"feat_old_{i}.py", "OLD = 1\n")


# ---------------------------------------------------------------------------
# 日志解析
# ---------------------------------------------------------------------------


class TestLogParsing:
    def test_parse_attempt_events_classifies_and_dedupes(self):
        lines = [
            _ok_line("11:31:44", "auto_evolve/engine/cost_tracker.py"),
            _rate_line("11:33:06", "auto_evolve/engine/feature_archive.py"),
            _const_line("12:19:00", "auto_evolve/engine/meta_evolution_gate.py"),
            _rollback_line("12:41:07", "auto_evolve/engine/weakness_cooldown.py"),
            # rsi_loop 的重复摘要行不能被计入
            "11:31:44 [yzt.engine.rsi_loop] INFO: agent 定期大改进完成 (round=1): 源码进化成功: x",
            "11:31:44 [yzt.engine.llm_rsi] INFO: 与落地无关的其他日志",
        ]
        events = sa.parse_attempt_events(lines)
        assert len(events) == 4
        assert [e.outcome for e in events] == ["success", "failed", "failed", "rollback"]
        assert [e.rule for e in events] == [
            "",
            "M-RATE-LIMIT",
            "M-CONSTITUTION",
            "M-FITNESS-ROLLBACK",
        ]
        assert events[0].target == "auto_evolve/engine/cost_tracker.py"

    def test_parse_frozen_verdicts(self):
        lines = [
            _frozen_line("11:54:33", "NEUTRAL", 13),
            _frozen_line("12:00:00", "NEUTRAL", 1),
            _frozen_line("12:10:00", "ACCEPT", 13),
            "12:11:00 [yzt.engine.rsi_loop] INFO: 无关",
        ]
        res = sa.parse_frozen_verdicts(lines)
        assert res["counts"] == {"ACCEPT": 1, "NEUTRAL": 2, "REJECT": 0}
        assert res["total"] == 3
        assert res["neutral_ratio"] == pytest.approx(0.667)
        assert res["coverage_min"] == 1
        assert res["coverage_max"] == 13


# ---------------------------------------------------------------------------
# 检测器
# ---------------------------------------------------------------------------


class TestDetectors:
    def test_frozen_underpowered_detected(self, tmp_path):
        root = tmp_path / "backend"
        _make_frozen(root, files=1, tests_per_file=2)
        verdicts = sa.parse_frozen_verdicts([_frozen_line("11:54:33")])
        out = sa.detect_frozen_underpowered(root, verdicts)
        assert len(out) == 1
        f = out[0]
        assert f.rule_id == "A-FROZEN-UNDERPOWERED"
        assert f.severity == "high"
        assert f.evidence["frozen_files"] == 1
        assert f.evidence["frozen_test_functions"] == 2
        assert f.evidence["neutral_ratio"] == 1.0
        assert f.requires_human is True

    def test_frozen_ok_when_enough_contracts(self, tmp_path):
        root = tmp_path / "backend"
        _make_frozen(root, files=5, tests_per_file=10)
        assert sa.detect_frozen_underpowered(root, None) == []

    def test_transient_gate_waste_detected(self, tmp_path):
        events = [
            sa.AttemptEvent("11:00:00", f"a{i}.py", "success") for i in range(7)
        ] + [
            sa.AttemptEvent("11:01:00", f"b{i}.py", "failed", "M-RATE-LIMIT")
            for i in range(3)
        ]
        out = sa.detect_transient_gate_waste(events)
        assert len(out) == 1
        f = out[0]
        assert f.rule_id == "A-TRANSIENT-GATE-WASTE"
        assert f.severity == "high"
        assert f.evidence["attempts"] == 10
        assert f.evidence["transient_rejects"] == 3
        assert f.evidence["ratio"] == 0.3
        assert f.evidence["by_rule"] == {"M-RATE-LIMIT": 3}


    def test_transient_gate_below_threshold(self):
        events = [
            sa.AttemptEvent("11:00:00", f"a{i}.py", "success") for i in range(98)
        ] + [sa.AttemptEvent("11:01:00", "b.py", "failed", "M-RATE-LIMIT")]
        assert sa.detect_transient_gate_waste(events) == []

    def test_protected_target_waste_detected(self):
        events = [
            sa.AttemptEvent("11:00:00", f"ok{i}.py", "success") for i in range(7)
        ] + [
            sa.AttemptEvent("11:01:00", "meta_evolution_gate.py", "failed", "M-CONSTITUTION"),
            sa.AttemptEvent("11:02:00", "meta_evolution_gate.py", "failed", "M-CONSTITUTION"),
            sa.AttemptEvent("11:03:00", "patch_integrity_gate.py", "failed", "M-CONSTITUTION"),
        ]
        out = sa.detect_protected_target_waste(events)
        assert len(out) == 1
        f = out[0]
        assert f.rule_id == "A-PROTECTED-TARGET-WASTE"
        assert f.evidence["protected_rejects"] == 3
        assert f.evidence["top_targets"][0] == {"target": "meta_evolution_gate.py", "count": 2}

    def test_protected_target_below_ratio_not_flagged(self):
        events = [
            sa.AttemptEvent("11:00:00", f"ok{i}.py", "success") for i in range(40)
        ] + [
            sa.AttemptEvent("11:01:00", "gate.py", "failed", "M-CONSTITUTION")
            for _ in range(3)
        ]
        assert sa.detect_protected_target_waste(events) == []

    def test_untested_critical_symbols(self, tmp_path):
        root = tmp_path / "backend"
        _make_critical_module(root, funcs=6, tested=1)
        out = sa.detect_untested_critical_symbols(
            root, critical_modules=["critical.py"], min_untested=5
        )
        assert len(out) == 1
        f = out[0]
        assert f.rule_id == "A-UNTESTED-CRITICAL-PATH"
        mod = f.evidence["modules"]["critical.py"]
        assert mod["functions"] == 6
        assert mod["untested"] == 5
        assert "fn_0" not in mod["untested_sample"]

    def test_untested_critical_all_covered(self, tmp_path):
        root = tmp_path / "backend"
        _make_critical_module(root, funcs=3, tested=3)
        assert (
            sa.detect_untested_critical_symbols(
                root, critical_modules=["critical.py"], min_untested=1
            )
            == []
        )

    def test_orphan_capabilities(self, tmp_path):
        root = tmp_path / "backend"
        _make_features(root, count=12, quarantine_files=3, runner_refs=0)
        out = sa.detect_orphan_capabilities(
            root, min_features=10, max_consumed_ratio=0.5, quarantine_min_files=3
        )
        rules = {f.rule_id for f in out}
        assert rules == {"A-UNCONSUMED-CAPABILITIES", "A-QUARANTINE-PILEUP"}
        unconsumed = next(f for f in out if f.rule_id == "A-UNCONSUMED-CAPABILITIES")
        assert unconsumed.evidence["features"] == 12
        assert unconsumed.evidence["consumed_in_engine"] == 0
        assert unconsumed.evidence["quarantine_files"] == 3


# ---------------------------------------------------------------------------
# 元发现账本
# ---------------------------------------------------------------------------


class TestMetaFindingLedger:
    def test_finding_id_is_stable(self):
        a = MetaFinding(rule_id="R-1", title="t", targets=["x.py"])
        b = MetaFinding(rule_id="R-1", title="different title", targets=["x.py"])
        c = MetaFinding(rule_id="R-1", title="t", targets=["y.py"])
        assert a.finding_id == b.finding_id
        assert a.finding_id != c.finding_id

    def test_record_run_dedupes_and_snapshots(self, tmp_path):
        ledger = MetaFindingLedger(tmp_path / "meta")
        f1 = MetaFinding(rule_id="A-X", title="t1", severity="high", evidence={"n": 1})
        f2 = MetaFinding(rule_id="A-Y", title="t2", severity="medium", evidence={"n": 2})
        r1 = ledger.record_run([f1, f2], "run-1")
        assert r1["new_count"] == 2
        assert r1["total"] == 2
        r2 = ledger.record_run([f1, f2], "run-2")
        assert r2["new_count"] == 0
        assert r2["total"] == 2
        assert len(ledger.load()) == 2
        snap = ledger.latest_snapshot()
        assert snap["run_id"] == "run-2"
        assert snap["finding_count"] == 2
        assert snap["summary"]["high"] == 1
        assert len(ledger.open_findings()) == 2

    def test_corrupt_ledger_line_is_tolerated(self, tmp_path):
        ledger = MetaFindingLedger(tmp_path / "meta")
        ledger.record_run([MetaFinding(rule_id="A-X", title="t1")], "run-1")
        with ledger.ledger_path.open("a", encoding="utf-8") as fh:
            fh.write("{bad json line\n")
        assert len(ledger.load()) == 1

    def test_record_run_with_no_dir_created_ok(self, tmp_path):
        ledger = MetaFindingLedger(tmp_path / "deep" / "meta")
        res = ledger.record_run([MetaFinding(rule_id="A-X", title="t")], "r")
        assert res["new_count"] == 1
        assert (tmp_path / "deep" / "meta" / "meta_findings.jsonl").exists()


# ---------------------------------------------------------------------------
# 端到端与 CLI
# ---------------------------------------------------------------------------


def _build_repo_and_log(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "backend"
    _make_frozen(root, files=1, tests_per_file=2)
    _make_critical_module(root, funcs=6, tested=1)
    _make_features(root, count=12, quarantine_files=3, runner_refs=0)
    lines = [
        # 11:22:08 之前的诱饵：不应计入本轮
        _rate_line("10:00:00", "auto_evolve/engine/decoy.py"),
        _rate_line("10:00:01", "auto_evolve/engine/decoy.py"),
        "11:22:08 [yzt.rsi_daemon] INFO: 启动",
        _ok_line("11:31:44", "auto_evolve/engine/cost_tracker.py"),
        _ok_line("11:49:02", "auto_evolve/engine/meta_learning_loop.py"),
        _ok_line("12:01:02", "auto_evolve/engine/vulkan_server.py"),
        _ok_line("12:10:00", "auto_evolve/engine/other.py"),
        _rollback_line("12:41:07", "auto_evolve/engine/weakness_cooldown.py"),
        _rate_line("12:42:00", "auto_evolve/engine/feature_archive.py"),
        _rate_line("12:43:00", "auto_evolve/engine/tech_debt_ledger.py"),
        _rate_line("12:44:00", "auto_evolve/engine/hybrid_router.py"),
        _const_line("12:45:00", "auto_evolve/engine/meta_evolution_gate.py"),
        _const_line("12:46:00", "auto_evolve/engine/meta_evolution_gate.py"),
        _const_line("12:47:00", "auto_evolve/engine/patch_integrity_gate.py"),
        _frozen_line("11:54:33", "NEUTRAL", 13),
    ]
    log = tmp_path / "daemon_stdout.log"
    _write(log, "\n".join(lines) + "\n")
    return root, log


class TestRunSelfAudit:
    def test_end_to_end_finds_all_gap_classes(self, tmp_path):
        root, log = _build_repo_and_log(tmp_path)
        thresholds = {
            "frozen_min_files": 5,
            "frozen_min_contracts": 50,
            "transient_min_rejects": 3,
            "transient_min_ratio": 0.05,
            "protected_min_rejects": 3,
            "protected_min_ratio": 0.10,
            "untested_min_symbols": 5,
            "unconsumed_min_features": 10,
            "unconsumed_max_ratio": 0.5,
            "quarantine_min_files": 3,
        }
        report = sa.run_self_audit(
            root,
            log_path=log,
            since="11:22:08",
            critical_modules=["critical.py"],
            thresholds=thresholds,
        )
        assert report.signals["log"]["since_found"] is True
        assert report.signals["log"]["lines_used"] == 13
        assert report.signals["attempts"]["total"] == 11
        rules = {f.rule_id for f in report.findings}
        assert {
            "A-FROZEN-UNDERPOWERED",
            "A-TRANSIENT-GATE-WASTE",
            "A-PROTECTED-TARGET-WASTE",
            "A-UNTESTED-CRITICAL-PATH",
            "A-UNCONSUMED-CAPABILITIES",
            "A-QUARANTINE-PILEUP",
        } <= rules
        assert report.signals["detector_errors"] == {}
        # findings 按严重度排序（high 在前）
        sev = [f.severity for f in report.findings]
        assert sev == sorted(sev, key=lambda s: sa.SEVERITY_ORDER[s])
        # 可 JSON 序列化 + Markdown 包含规则
        payload = json.dumps(report.to_dict(), ensure_ascii=False)
        assert "A-FROZEN-UNDERPOWERED" in payload
        md = sa.render_markdown(report)
        assert "# 自审报告" in md
        assert "A-TRANSIENT-GATE-WASTE" in md
        assert str(report.signals["attempts"]["total"]) in md

    def test_missing_log_does_not_raise(self, tmp_path):
        root = tmp_path / "empty_backend"
        report = sa.run_self_audit(
            root, log_path=tmp_path / "nope.log", since="11:22:08"
        )
        assert report.signals["attempts"]["total"] == 0
        assert report.signals["log"]["lines_total"] == 0
        # 空仓库仍应报告 frozen 集缺失（0 文件 / 0 契约）
        assert any(f.rule_id == "A-FROZEN-UNDERPOWERED" for f in report.findings)


class TestCli:
    def test_main_writes_reports_and_ledger(self, tmp_path, capsys):
        root, log = _build_repo_and_log(tmp_path)
        data_dir = tmp_path / "meta"
        json_out = tmp_path / "report.json"
        md_out = tmp_path / "report.md"
        rc = sa.main(
            [
                "--backend-root",
                str(root),
                "--log",
                str(log),
                "--since",
                "11:22:08",
                "--data-dir",
                str(data_dir),
                "--json-out",
                str(json_out),
                "--md-out",
                str(md_out),
            ]
        )
        assert rc == 0
        assert json_out.exists() and md_out.exists()
        payload = json.loads(json_out.read_text(encoding="utf-8"))
        assert payload["findings"]
        ledger = MetaFindingLedger(data_dir)
        snap = ledger.latest_snapshot()
        assert snap["run_id"] == payload["run_id"]
        assert snap["finding_count"] == len(payload["findings"])
        out = capsys.readouterr().out
        assert "自审报告" in out
        assert "[ledger]" in out
