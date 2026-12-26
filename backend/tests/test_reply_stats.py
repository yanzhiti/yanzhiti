# -*- coding: utf-8 -*-
"""Reply-approval statistics (effect dashboard v0.1) tests."""

import json
from datetime import datetime, timedelta

import pytest

from yanzhiti.app.channels.wecom import reply_stats


@pytest.fixture
def stats_root(monkeypatch, tmp_path):
    root = tmp_path / "working"
    monkeypatch.setattr("yanzhiti.constant.WORKING_DIR", root, raising=False)
    return root


def _write_event(root, entry):
    day = datetime.fromtimestamp(entry["ts"])
    path = root / "reply_stats" / f"events-{day.strftime('%Y%m%d')}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def test_record_unknown_kind_dropped(stats_root):
    assert reply_stats.record_reply_event("bogus") is False
    assert not (stats_root / "reply_stats").exists()


def test_record_and_aggregate_basic(stats_root):
    now = datetime.now().timestamp()
    assert reply_stats.record_reply_event("held", rid="r1", text_len=42)
    assert reply_stats.record_reply_event("held", rid="r2", text_len=10)
    assert reply_stats.record_reply_event("approved", rid="r1", extra={"wait_min": 2.0})
    assert reply_stats.record_reply_event("denied", rid="r2", extra={"wait_min": 6.5})

    m = reply_stats.aggregate(days=1)
    assert m["drafts_held"] == 2
    assert m["approved"] == 1
    assert m["denied"] == 1
    assert m["adoption_rate"] == 0.5
    assert m["blocked"] == 1
    assert m["avg_approval_wait_min"] == 4.2
    assert m["est_hours_saved"] == 0.03
    assert m["first_response_p50_ms"] is None


def test_night_ratio_and_reasons(stats_root):
    today = datetime.now().replace(hour=23, minute=0, second=0, microsecond=0)
    day_shift = datetime.now().replace(hour=14, minute=0, second=0, microsecond=0)
    _write_event(
        stats_root,
        {"ts": today.timestamp(), "kind": "held", "rid": "n1"},
    )
    _write_event(
        stats_root,
        {"ts": day_shift.timestamp(), "kind": "held", "rid": "d1"},
    )
    _write_event(
        stats_root,
        {
            "ts": day_shift.timestamp(),
            "kind": "denied",
            "rid": "d1",
            "reason": "价格错误",
        },
    )

    m = reply_stats.aggregate(days=1)
    assert m["drafts_held"] == 2
    assert m["night_drafts"] == 1
    assert m["night_ratio"] == 0.5
    assert m["denial_reasons_top5"] == {"价格错误": 1}


def test_aggregate_empty_window(stats_root):
    m = reply_stats.aggregate(days=7)
    assert m["drafts_held"] == 0
    assert m["adoption_rate"] is None
    assert m["night_ratio"] is None
    assert m["est_hours_saved"] == 0


def test_export_csv_rows(tmp_path, stats_root):
    now = datetime.now().timestamp()
    yesterday = (datetime.now() - timedelta(days=1)).timestamp()
    for ts in (now, now, yesterday):
        pass
    _write_event(stats_root, {"ts": now, "kind": "held", "rid": "a"})
    _write_event(stats_root, {"ts": now, "kind": "approved", "rid": "a"})
    _write_event(
        stats_root,
        {"ts": yesterday, "kind": "held", "rid": "b"},
    )
    _write_event(stats_root, {"ts": yesterday, "kind": "denied", "rid": "b"})

    out = tmp_path / "report.csv"
    result = reply_stats.export_csv(out, days=30)

    assert result == out
    lines = out.read_text(encoding="utf-8-sig").strip().splitlines()
    assert lines[0].startswith("date,drafts_held,approved")
    assert len(lines) == 3
    assert ",1,1," in lines[1] or ",1,1," in lines[2]


def test_render_weekly_markdown(stats_root):
    metrics = reply_stats.aggregate(days=7)
    text = reply_stats.render_weekly_markdown(metrics, week_label="第 1 周")

    assert "【AI员工周报】第 1 周" in text
    assert "采纳率" in text
    assert "估算值" in text
    assert "本地设备" in text


def test_corrupt_line_skipped(stats_root):
    path = (
        stats_root
        / "reply_stats"
        / (f"events-{datetime.now().strftime('%Y%m%d')}.jsonl")
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("{not json}\n")
        f.write(json.dumps({"ts": datetime.now().timestamp(), "kind": "held"}) + "\n")

    m = reply_stats.aggregate(days=1)
    assert m["drafts_held"] == 1
