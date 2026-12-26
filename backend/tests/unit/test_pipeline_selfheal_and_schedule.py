# -*- coding: utf-8 -*-
"""自愈挂钩与配方定时任务构建的单元测试。"""

from __future__ import annotations

import asyncio

import pytest

from yanzhiti.agents.skills.pipeline_runner import (
    _feed_review_failures,
    run_pipeline,
    set_completer,
    set_error_ledger_feeder,
)
from tests.unit.test_pipeline_runner import FakeCompleter


@pytest.fixture(autouse=True)
def _reset_feeder():
    set_error_ledger_feeder(None)
    yield
    set_error_ledger_feeder(None)


def test_persistent_review_fail_feeds_error_ledger(data_root):
    fed: list[tuple[str, list[str]]] = []
    set_error_ledger_feeder(lambda sid, texts: fed.append((sid, texts)))

    def _fail():
        return {
            "verdict": "fail",
            "blockers": ["范围未定义", "API 原子性冲突"],
            "majors": [],
            "suggestions": [],
            "role_notes": {},
        }

    set_completer(FakeCompleter(review_verdicts=[_fail(), _fail()]))
    asyncio.run(run_pipeline("product-delivery", {"goal": "g"}))

    assert len(fed) == 1
    stage_id, texts = fed[0]
    assert stage_id == "prd"
    assert texts == ["范围未定义", "API 原子性冲突"]


def test_pass_review_does_not_feed_ledger(data_root):
    fed: list[tuple[str, list[str]]] = []
    set_error_ledger_feeder(lambda sid, texts: fed.append((sid, texts)))
    set_completer(FakeCompleter())
    asyncio.run(run_pipeline("product-delivery", {"goal": "g"}))
    assert fed == []


def test_default_feeder_swallows_missing_auto_evolve(data_root):
    """默认 feeder 在 auto_evolve 不可用时静默降级，不抛异常。"""
    _feed_review_failures("prd", ["任意阻断项"])


def test_build_recipe_cron_spec_matches_cron_model():
    from pydantic import ValidationError

    from yanzhiti.app.crons.models import CronJobSpec
    from yanzhiti.app.routers.recipes import build_recipe_cron_spec

    payload = build_recipe_cron_spec(
        "daily-news-digest",
        "每日资讯摘要",
        "整理 AI 热点",
        cron="0 8 * * *",
        inputs={"topic": "AI"},
        channel="console",
    )
    assert payload["task_type"] == "text"
    assert payload["text"] == "整理 AI 热点"
    assert payload["dispatch"]["target"]["session_id"] == (
        "recipe-daily-news-digest"
    )
    assert payload["meta"]["kind"] == "yanzhiti.recipe"

    # 必须能通过既有 CronJobSpec 模型校验（id 由服务端生成）
    job = CronJobSpec.model_validate({**payload, "id": "job-1"})
    assert job.schedule.cron == "0 8 * * *"
    assert job.dispatch.channel == "console"

    with pytest.raises(ValidationError):
        CronJobSpec.model_validate(
            {**payload, "schedule": {"type": "cron", "cron": "bad"}}
        )
