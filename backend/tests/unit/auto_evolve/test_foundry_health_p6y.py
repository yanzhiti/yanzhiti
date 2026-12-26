# -*- coding: utf-8 -*-
"""Tests for already_running skipped-event observability (P6-Y)."""

import importlib.util
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "foundry_health_p6y",
    Path(__file__).resolve().parents[3] / "scripts" / "foundry_health.py")
fh = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fh)

_SKIP_LINE = (
    "21:25:17 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 跳过触发 "
    "round=8256 skipped=already_running（上一轮 FeatureFoundry 线程仍在运行）"
)


def _write_log(tmp_path, lines):
    p = tmp_path / "runtime.log"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(p)


def test_skipped_recognized_and_next_round_recomputed(tmp_path):
    lines = [
        "21:13:46 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8244)",
        _SKIP_LINE,
        "21:41:47 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8268)",
    ]
    res = fh.extract_foundry_events(_write_log(tmp_path, lines), limit=10, every=12)
    assert res["trigger_rounds"] == [8244, 8268]
    assert res["skipped_rounds"] == [8256]
    assert res["last_trigger_round"] == 8268
    assert res["next_expected_round"] == 8280
    kinds = [e["kind"] for e in res["events"]]
    assert "skipped" in kinds
    assert kinds.count("trigger") == 2
    text = fh.format_foundry_events(res)
    assert "跳过触发轮次(1): 8256" in text
    assert "[skipped] 21:25:17 round=8256" in text
    assert "下一次预期触发 round=8280" in text


def test_next_expected_skips_trailing_skipped_cycle(tmp_path):
    lines = [
        "21:13:46 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8244)",
        _SKIP_LINE,
    ]
    res = fh.extract_foundry_events(_write_log(tmp_path, lines), limit=10, every=12)
    assert res["last_trigger_round"] == 8244
    assert res["next_expected_round"] == 8268


def test_normal_triggers_unaffected_without_skipped_lines(tmp_path):
    lines = [
        "18:24:35 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8112)",
        "18:44:05 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8124)",
        "19:00:00 [yzt.engine.rsi_loop] INFO: [FeatureFoundry] 触发自主造功能 (round=8136)",
    ]
    res = fh.extract_foundry_events(_write_log(tmp_path, lines), limit=10, every=12)
    assert res["trigger_rounds"] == [8112, 8124, 8136]
    assert res["skipped_rounds"] == []
    assert res["next_expected_round"] == 8148
    assert "跳过触发轮次" not in fh.format_foundry_events(res)


def test_acceptance_unchanged_shape():
    acc = fh.evaluate_acceptance([], 20, features_dir="nonexistent", queue_path="nonexistent")
    assert set(acc.keys()) >= {"checks", "overall", "window"}
    assert "foundry_events" not in acc
    assert "skipped_rounds" not in acc
