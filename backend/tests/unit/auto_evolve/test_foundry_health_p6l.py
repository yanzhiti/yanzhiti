# -*- coding: utf-8 -*-
"""Tests for --foundry-events read-only view of scripts/foundry_health.py (P6-L)."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health_p6l",
    Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)


def _write_log(tmp_path, lines):
    p = tmp_path / "runtime.log"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(p)


_SAMPLE = [
    "18:24:35 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8112)",
    "18:25:01 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] 契约解析失败(max_tokens=6000, truncated=False): contract_parse_failed(truncated=False): blocks=0 head='x'",
    "18:25:19 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] foo 自校验未过 1 例（attempt=1）",
    "18:30:07 [yzt.engine.feature_foundry] WARNING: [FeatureFoundry] 新能力回滚: foo — overser_reject",
    "18:44:05 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8124)",
    "18:44:27 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] bar 自校验未过 1 例（attempt=1）",
    "19:00:00 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8136)",
    "19:00:05 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] baz 重复失败点 已收敛",
    "19:00:10 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] 新能力回填: baz",
    "19:00:12 [yzt.engine.feature_foundry] INFO: [FeatureFoundry] 终态落账: baz status=adopted",
    "19:05:00 [other] INFO: unrelated line",
]


def test_extract_events_rounds_and_next(tmp_path):
    log = _write_log(tmp_path, _SAMPLE)
    res = fh.extract_foundry_events(log, limit=2, every=12)
    assert res["last_trigger_round"] == 8136
    assert res["next_expected_round"] == 8148
    assert res["trigger_rounds"] == [8124, 8136]
    rounds = {e["round"] for e in res["events"]}
    assert rounds == {8124, 8136}
    kinds = {e["kind"] for e in res["events"]}
    assert {"trigger", "selfcheck_failed", "repeated_failure",
            "capability_backfill", "terminal"} <= kinds
    triggers = [e for e in res["events"] if e["kind"] == "trigger"]
    assert triggers[0]["elapsed_s"] == 22
    assert triggers[1]["elapsed_s"] == 12


def test_extract_includes_8112_and_failure_line(tmp_path):
    log = _write_log(tmp_path, _SAMPLE)
    res = fh.extract_foundry_events(log, limit=10, every=12)
    assert res["trigger_rounds"] == [8112, 8124, 8136]
    text = fh.format_foundry_events(res)
    assert "round=8112" in text
    assert "round=8124" in text
    assert "[contract_parse_failed] 18:25:01 round=8112" in text
    assert "下一次预期触发 round=8148" in text


def test_next_expected_from_last_8124(tmp_path):
    lines = _SAMPLE[:6]
    log = _write_log(tmp_path, lines)
    res = fh.extract_foundry_events(log, limit=10, every=12)
    assert res["last_trigger_round"] == 8124
    assert res["next_expected_round"] == 8136
    assert "下一次预期触发 round=8136" in fh.format_foundry_events(res)


def test_every_from_env(tmp_path):
    log = _write_log(tmp_path, _SAMPLE)
    res = fh.extract_foundry_events(log, limit=10, env={"YZT_FEATURE_FOUNDRY_EVERY": "6"})
    assert res["every"] == 6
    assert res["next_expected_round"] == 8142


def test_missing_log_is_empty(tmp_path):
    res = fh.extract_foundry_events(str(tmp_path / "none.log"), limit=10)
    assert res["last_trigger_round"] is None
    assert res["next_expected_round"] is None
    assert res["events"] == []
    assert "(无)" in fh.format_foundry_events(res)


def test_main_foundry_events_json(tmp_path, capsys):
    log = _write_log(tmp_path, _SAMPLE)
    rc = fh.main(["--foundry-events", "--runtime-log", log, "--events-limit", "10", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    assert '"last_trigger_round": 8136' in out
    assert '"next_expected_round": 8148' in out


def test_acceptance_unchanged_shape():
    acc = fh.evaluate_acceptance([], 20, features_dir="nonexistent", queue_path="nonexistent")
    assert set(acc.keys()) >= {"checks", "overall", "window"}
    assert "foundry_events" not in acc
