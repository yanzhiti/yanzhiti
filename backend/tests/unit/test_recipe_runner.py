# -*- coding: utf-8 -*-
"""Tests for the recipe layer（P3 移植）。"""

# pylint: disable=redefined-outer-name

from __future__ import annotations

import asyncio

import pytest
import yaml

from yanzhiti.agents.skills.recipe_runner import (
    get_recipe,
    list_recipes,
    render_goal,
    render_inputs,
    run_recipe,
    to_cron_payload,
)


def test_builtin_recipes_discovered():
    names = list_recipes()
    assert "daily-news-digest" in names
    assert "product-delivery" in names


def test_render_inputs_fills_defaults_and_validates_required():
    ok_spec = {
        "inputs": {
            "topic": {"default": "AI"},
            "must": {"default": "", "required": True},
        },
    }
    filled = render_inputs(ok_spec, {"must": "provided"})
    assert filled == {"topic": "AI", "must": "provided"}
    with pytest.raises(ValueError, match="required"):
        render_inputs(ok_spec, {})


def test_render_goal_and_unresolved_placeholders():
    spec = {
        "goal_template": "整理 {topic} 的热点，输出到 {channel}",
        "inputs": {"topic": {"default": "AI"}, "channel": "console"},
    }
    goal = render_goal(spec, {"topic": "开源模型"})
    assert goal == "整理 开源模型 的热点，输出到 console"
    bad = dict(spec)
    bad["goal_template"] = "未知占位 {nope}"
    with pytest.raises(ValueError, match="unresolved"):
        render_goal(bad, {})


def test_run_recipe_skill_engine_dispatches_real_skill(data_root):
    result = asyncio.run(
        run_recipe("daily-news-digest", {"topic": "大模型"}),
    )
    assert result["recipe"] == "daily-news-digest"
    assert result["engine"] == "skill"
    assert "大模型" in result["goal"]
    # news-zh 是仓库内置真实技能 → 结构化分发命中
    assert result["dispatch"].get("dispatched_to") in (
        "real_skill",
        "real_module",
    )


def test_start_background_rejects_non_pipeline_recipe(data_root):
    from yanzhiti.agents.skills.recipe_runner import (
        start_recipe_background,
    )

    with pytest.raises(ValueError, match="pipeline"):
        asyncio.run(
            start_recipe_background("daily-news-digest", {"topic": "x"}),
        )


def test_start_background_pipeline_recipe_emits_events(data_root):
    from yanzhiti.agents.skills.pipeline_runner import (
        iter_pipeline_events,
        set_completer,
    )
    from yanzhiti.agents.skills.recipe_runner import (
        start_recipe_background,
    )

    async def _fake(system, user):
        return "# out"

    set_completer(_fake)

    async def main():
        started = await start_recipe_background(
            "product-delivery",
            {"requirement": "冒烟配方"},
        )
        assert started["recipe"] == "product-delivery"
        assert started["status"] == "started"
        kinds = []
        async for kind, _idx, payload in iter_pipeline_events(
            started["run_id"],
        ):
            if kind != "event":
                continue
            kinds.append(payload.get("event"))
            if payload.get("event") in ("done", "error"):
                break
        assert kinds[0] == "started" and kinds[-1] == "done"
        assert kinds.count("stage_start") == 4

    asyncio.run(asyncio.wait_for(main(), timeout=30))


def test_get_builtin_recipe_and_cron_payload():
    spec = get_recipe("daily-news-digest")
    assert spec["engine"] == "skill"
    payload = to_cron_payload("daily-news-digest")
    assert payload["cron"] == "0 8 * * *"
    assert payload["meta"]["kind"] == "yanzhiti.recipe"
    assert payload["meta"]["recipe"] == "daily-news-digest"


def test_user_recipe_overrides_builtin(data_root):
    user_dir = data_root / "recipes"
    user_dir.mkdir(parents=True, exist_ok=True)
    (user_dir / "daily-news-digest.recipe.yaml").write_text(
        yaml.safe_dump(
            {
                "name": "daily-news-digest",
                "engine": "skill",
                "target": "news-en",
                "goal_template": "hello {topic}",
                "inputs": {"topic": {"default": "T"}},
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    spec = get_recipe("daily-news-digest")
    assert spec["target"] == "news-en"
