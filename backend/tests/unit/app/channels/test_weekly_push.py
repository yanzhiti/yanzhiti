# -*- coding: utf-8 -*-
"""Weekly report push scheduler tests."""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from yanzhiti.app.channels.wecom import reply_stats, weekly_push


@pytest.fixture(autouse=True)
def reset_task():
    weekly_push.stop_weekly_push()
    yield
    weekly_push.stop_weekly_push()


@pytest.fixture
def env_off(monkeypatch):
    monkeypatch.delenv("YANZHITI_WEEKLY_REPORT_ENABLED", raising=False)
    monkeypatch.delenv("YANZHITI_WEEKLY_REPORT_CHAT_ID", raising=False)


@pytest.fixture
def env_on(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_CHAT_ID", "wr_chat")


def test_disabled_by_default(env_off):
    assert weekly_push.maybe_start_weekly_push(object()) is False
    assert weekly_push._task is None


def test_enabled_without_chat_id_rejected(monkeypatch):
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_ENABLED", "1")
    monkeypatch.delenv("YANZHITI_WEEKLY_REPORT_CHAT_ID", raising=False)
    assert weekly_push.maybe_start_weekly_push(object()) is False


def test_invalid_day_rejected(monkeypatch):
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_CHAT_ID", "x")
    monkeypatch.setenv("YANZHITI_WEEKLY_REPORT_DAY", "funday")
    assert weekly_push.maybe_start_weekly_push(object()) is False


async def test_start_creates_task_when_valid(env_on, manager_mock):
    assert weekly_push.maybe_start_weekly_push(manager_mock) is True
    assert weekly_push._task is not None


async def test_start_is_idempotent(env_on, manager_mock):
    assert weekly_push.maybe_start_weekly_push(manager_mock) is True
    assert weekly_push.maybe_start_weekly_push(manager_mock) is False


def test_next_run_same_day_future():
    cfg = weekly_push.WeeklyPushConfig()
    cfg.weekday = 0
    cfg.hour = 9
    now = datetime(2026, 8, 24, 8, 0)  # Monday 08:00
    nxt = weekly_push._next_run(cfg, now)
    assert nxt == datetime(2026, 8, 24, 9, 0)


def test_next_run_rolls_to_next_week():
    cfg = weekly_push.WeeklyPushConfig()
    cfg.weekday = 0
    cfg.hour = 9
    now = datetime(2026, 8, 24, 10, 0)  # Monday 10:00 (after 09:00)
    nxt = weekly_push._next_run(cfg, now)
    assert nxt == datetime(2026, 8, 31, 9, 0)


async def test_push_once_sends_report(
    manager_mock, workspace_mock, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    reply_stats.record_reply_event("held", rid="r1")
    reply_stats.record_reply_event("approved", rid="r1")

    cfg = weekly_push.WeeklyPushConfig()
    cfg.chat_id = "grp1"
    ok = await weekly_push._push_once(manager_mock, cfg)

    assert ok is True
    manager_mock.get_agent.assert_awaited_once_with(cfg.agent_id)
    kwargs = workspace_mock.channel_manager.send_text.await_args.kwargs
    assert kwargs["session_id"] == "wecom:group:grp1"
    assert kwargs["channel"] == "wecom"
    assert "AI员工周报" in kwargs["text"]


async def test_push_once_returns_false_and_survives_errors(
    manager_mock, monkeypatch, tmp_path
):
    monkeypatch.setattr(
        "yanzhiti.constant.WORKING_DIR", tmp_path / "working", raising=False
    )
    manager_mock.get_agent.side_effect = RuntimeError("down")

    cfg = weekly_push.WeeklyPushConfig()
    assert await weekly_push._push_once(manager_mock, cfg) is False
