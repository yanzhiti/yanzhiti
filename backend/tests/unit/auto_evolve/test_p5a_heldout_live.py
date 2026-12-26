# -*- coding: utf-8 -*-
"""P5-A: live held-out evaluator tests (mocked model; no network)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.benchmark import heldout

SECRET = "sk-super-secret-test-key-123"


def _cfg():
    return {
        "base_url": "https://example.invalid/api/plan/v3",
        "model": "fake-k3-flash",
        "api_key": SECRET,
    }


def _ok_reply(answer):
    return 200, {
        "choices": [{"message": {"content": json.dumps({"answer": answer})}}],
        "usage": {"total_tokens": 12},
    }


def _fake_answers():
    answers = {
        "live_norm_text": "Alpha Beta Gamma",
        "live_sum_evens": 30,
        "live_dedupe_order": ["b", "a", "c"],
        "live_parse_json": {"k": [1, 2], "ok": True},
        "live_binary_search": 3,
        "live_sliding_max": [3, 3, 5, 5, 6, 7],
    }
    prompts = [t["prompt"] for t in heldout.LIVE_TASKS]
    ids = [t["id"] for t in heldout.LIVE_TASKS]

    def _post(url, headers, payload, timeout):
        user_msg = payload["messages"][-1]["content"]
        idx = prompts.index(user_msg)
        return _ok_reply(answers[ids[idx]])

    return _post


def test_live_schema_and_real_model_flags_real_tasks(monkeypatch):
    monkeypatch.setattr(heldout, "_resolve_live_config", lambda: _cfg())
    result = heldout.evaluate_heldout_live(
        max_tasks=3, http_post=_fake_answers(), config=_cfg())
    assert result["benchmark"] == "p5a-heldout-live"
    assert result["fixture"] is False
    assert result["real_model"] is True
    assert result["model"] == "fake-k3-flash"
    assert result["task_count"] == 3
    assert result["passed_count"] == 3
    assert result["verdict"] == "PASS"
    assert result["degraded"] is False
    for item in result["tasks"]:
        assert item["kind"] == "live_model_task"
        assert item["prompt"]
        assert "response_excerpt" in item and item["response_excerpt"]
        assert item["passed"] is True
        assert item["duration_ms"] >= 0


def test_live_default_max_tasks_is_bounded():
    result = heldout.evaluate_heldout_live(
        max_tasks=heldout.LIVE_MAX_TASKS,
        http_post=_fake_answers(), config=_cfg())
    assert heldout.LIVE_MAX_TASKS == 3
    assert result["task_count"] == 3
    assert result["budget"]["max_tasks"] == 3


def test_live_rate_limit_degrades_without_retry():
    calls = []

    def _post(url, headers, payload, timeout):
        calls.append(payload)
        return 429, {"error": {"message": "rate limit exceeded", "code": 429}}

    result = heldout.evaluate_heldout_live(
        max_tasks=3, http_post=_post, config=_cfg())
    assert len(calls) == 1  # no retries, rest skipped
    assert result["task_count"] == 3
    assert result["passed_count"] == 0
    assert result["verdict"] == "FAIL"
    assert result["degraded"] is True
    assert result["stop_reason"] == "rate_limited"
    assert result["tasks"][0]["error"] == "http_429"
    assert result["tasks"][0]["reason"] == "rate_limited"
    assert result["tasks"][1]["skipped"] is True
    assert result["tasks"][2]["skipped"] is True


def test_live_timeout_degrades_and_records_error():
    def _post(url, headers, payload, timeout):
        raise TimeoutError("timed out reading response")

    result = heldout.evaluate_heldout_live(
        max_tasks=2, timeout=0.5, http_post=_post, config=_cfg())
    assert result["degraded"] is True
    assert result["tasks"][0]["passed"] is False
    assert result["tasks"][0]["error"] == "TimeoutError"
    assert result["tasks"][0]["reason"] == "request_failed"
    assert result["tasks"][1]["skipped"] is True


def test_live_secret_never_leaks_in_errors_or_output():
    def _post(url, headers, payload, timeout):
        # Simulate a server echoing the bearer key back in an error body.
        return 401, {"error": {"message": f"bad key {SECRET}"}}

    result = heldout.evaluate_heldout_live(
        max_tasks=1, http_post=_post, config=_cfg())
    dumped = json.dumps(result, ensure_ascii=False)
    assert SECRET not in dumped
    assert "***" in dumped
    assert "api_key" not in result
    assert result["api_key_redacted"] is True


def test_live_secret_redacted_in_response_excerpt():
    def _post(url, headers, payload, timeout):
        return 200, {
            "choices": [{"message": {"content": json.dumps(
                {"answer": f"leak {SECRET}"})}}],
            "usage": {"total_tokens": 10},
        }

    result = heldout.evaluate_heldout_live(
        max_tasks=1, http_post=_post, config=_cfg())
    assert SECRET not in json.dumps(result, ensure_ascii=False)
    assert result["tasks"][0]["passed"] is False


def test_live_token_budget_stops_further_requests():
    calls = []

    def _post(url, headers, payload, timeout):
        calls.append(payload)
        return 200, {
            "choices": [{"message": {"content": '{"answer": "x"}'}}],
            "usage": {"total_tokens": 100},
        }

    result = heldout.evaluate_heldout_live(
        max_tasks=3, max_tokens=50, http_post=_post, config=_cfg())
    assert len(calls) == 1
    assert result["budget"]["tokens_used_est"] >= 50
    assert result["degraded"] is True
    assert result["stop_reason"] == "token_budget_exceeded"
    assert result["tasks"][1]["skipped"] is True


def test_live_time_budget_stops_before_second_task():
    calls = []

    def _post(url, headers, payload, timeout):
        calls.append(payload)
        import time as _time
        _time.sleep(0.05)
        return _ok_reply("Alpha Beta Gamma")

    result = heldout.evaluate_heldout_live(
        max_tasks=3, budget_sec=0.02, http_post=_post, config=_cfg())
    assert len(calls) == 1
    assert result["degraded"] is True
    assert result["stop_reason"] == "time_budget_exceeded"
    assert result["tasks"][0]["passed"] is True
    assert result["tasks"][1]["skipped"] is True
    assert result["tasks"][2]["skipped"] is True


def test_live_missing_config_degrades():
    result = heldout.evaluate_heldout_live(
        max_tasks=2, http_post=None,
        config={"base_url": "", "model": "", "api_key": ""})
    assert result["degraded"] is True
    assert result["tasks"][0]["error"] == "config_missing"
    assert result["real_model"] is True


def test_live_cli_writes_live_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(heldout, "evaluate_heldout_live",
                        lambda **kw: _fake_live_result())
    out = tmp_path / "heldout-live-test.json"
    rc = heldout.main(["--mode", "live", "--out", str(out)])
    assert rc == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["fixture"] is False and data["real_model"] is True
    printed = json.loads(capsys.readouterr().out.strip())
    assert printed["real_model"] is True and printed["out"] == str(out)


def _fake_live_result():
    return {
        "benchmark": "p5a-heldout-live", "mode": "live",
        "fixture": False, "real_model": True, "model": "fake-k3-flash",
        "task_count": 1, "passed_count": 1, "verdict": "PASS",
        "degraded": False, "tasks": [],
    }


def test_live_default_output_path_is_live_file():
    p = heldout.default_live_output_path("2026-12-26")
    assert p.name == "heldout-live-2026-12-26.json"


def test_fixture_mode_regression_unchanged(tmp_path):
    result = heldout.evaluate_heldout(include_adopted=False)
    assert result["fixture"] is True
    assert result["real_model"] is False
    assert result["task_count"] == 6
    assert result["passed_count"] == 6
    assert result["verdict"] == "PASS"
    out = heldout.write_result(result, tmp_path / "heldout-fixture.json")
    loaded = json.loads(out.read_text(encoding="utf-8"))
    assert loaded["real_model"] is False and loaded["fixture"] is True
    out2 = tmp_path / "heldout-cli.json"
    assert heldout.main(["--out", str(out2), "--no-adopted"]) == 0
    data = json.loads(out2.read_text(encoding="utf-8"))
    assert data["fixture"] is True and data["real_model"] is False
