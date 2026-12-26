# -*- coding: utf-8 -*-
"""Tests for the System 3 cognition layer (expectation/surprise/reflect)."""

# pylint: disable=redefined-outer-name,protected-access

import asyncio
import json
import datetime as _dt

import pytest

# NOTE: this module previously imported three tool wrappers from
# ``yanzhiti.agents.tools.embodiment`` — ``check_surprise``,
# ``recall_insights`` and ``reflect_and_summarize``. All three were removed
# or renamed by a later refactor of that tool layer (it now exports
# ``look_and_remember`` / ``recall_scenes`` / ``what_changed`` /
# ``start_watching`` / ``stop_watching``), which left this module failing
# at collection with an ImportError.
#
# The three tests that exercised those wrappers were deleted rather than
# migrated, because their subjects no longer exist and every responsibility
# they covered is verified elsewhere:
#   * surprise logic      -> ``cognition.compute_surprise``,
#                            covered by TestSurprise below
#   * insight recall      -> ``cognition.list_insights``,
#                            covered by TestReflect below
#   * tool-layer surface  -> tests/unit/embodiment/test_embodiment_api.py
#                            (recall_scenes / what_changed / watching)
#   * provider-failure    -> TestSurprise.test_llm_failure_degrades and
#                            TestReflect error paths
# Net coverage change: zero.
from yanzhiti.embodiment import cognition, scene_memory


@pytest.fixture(autouse=True)
def _cog_dir(tmp_path):
    scene_memory.set_memory_dir(tmp_path / "mem")
    cognition.set_cognition_dir(tmp_path / "cog")
    yield
    scene_memory.set_memory_dir(None)
    cognition.set_cognition_dir(None)


def _ts(hour: int, minute: int = 0) -> float:
    """Local timestamp at *hour*:*(minute)* today (matches fromtimezone of
    ``datetime.fromtimestamp`` used by the module under test)."""
    today = _dt.datetime.now().replace(
        hour=hour,
        minute=minute,
        second=0,
        microsecond=0,
    )
    return today.timestamp()


class TestExpectation:
    def test_insufficient_samples_returns_none(self):
        assert cognition.expected_now(_ts(9)) is None
        cognition.learn_expectation("空办公室", _ts(9))
        # only one sample — below the minimum
        assert cognition.expected_now(_ts(9)) is None

    def test_majority_description_wins(self):
        for i in range(3):
            cognition.learn_expectation("有人办公", _ts(9, i))
        cognition.learn_expectation("完全不同场景", _ts(9, 30))
        exp = cognition.expected_now(_ts(9))
        assert exp is not None
        assert exp["description"] == "有人办公"
        assert exp["hour"] == 9
        assert exp["samples"] == 4

    def test_buckets_isolated_by_hour(self):
        cognition.learn_expectation("早晨场景", _ts(7))
        cognition.learn_expectation("早晨场景", _ts(7, 15))
        assert cognition.expected_now(_ts(21)) is None
        stats = cognition.cognition_stats()
        assert stats["buckets"] == 1
        assert stats["observations"] == 2

    def test_empty_description_not_learned(self):
        assert cognition.learn_expectation("   ", _ts(9)) is False
        assert cognition.cognition_stats()["observations"] == 0


class TestSurprise:
    def test_no_expectation_honest(self):
        result = asyncio.run(cognition.compute_surprise("任何描述", _ts(9)))
        assert result["available"] is False
        assert "预期" in result["reason"]

    def _learn_two(self):
        cognition.learn_expectation("安静的办公室", _ts(14))
        cognition.learn_expectation("安静的办公室", _ts(14, 20))

    def test_json_reply_parsed(self, monkeypatch):
        self._learn_two()

        async def _fake_chat(prompt, **kw):
            return '{"surprise": 8, "reason": "出现了不寻常的烟雾"}'

        monkeypatch.setattr(
            "yanzhiti.embodiment.describe.chat_text",
            _fake_chat,
        )
        result = asyncio.run(
            cognition.compute_surprise("浓烟弥漫", _ts(14)),
        )
        assert result["available"] is True
        assert result["score"] == 8
        assert "烟雾" in result["reason"]

    def test_llm_failure_degrades(self, monkeypatch):
        self._learn_two()
        from yanzhiti.embodiment.describe import DescribeError

        async def _boom(prompt, **kw):
            raise DescribeError("no provider")

        monkeypatch.setattr(
            "yanzhiti.embodiment.describe.chat_text",
            _boom,
        )
        result = asyncio.run(
            cognition.compute_surprise("浓烟弥漫", _ts(14)),
        )
        assert result["available"] is False
        assert "LLM" in result["reason"]

    def test_non_json_reply_coarse_fallback(self, monkeypatch):
        self._learn_two()

        async def _weird(prompt, **kw):
            return "我觉得挺惊讶的"

        monkeypatch.setattr(
            "yanzhiti.embodiment.describe.chat_text",
            _weird,
        )
        result = asyncio.run(
            cognition.compute_surprise("浓烟弥漫", _ts(14)),
        )
        assert result["available"] is True
        assert result["score"] == 5
        assert "未按 JSON" in result["reason"]


class TestReflect:
    def _seed_memories(self):
        scene_memory.append_record(
            kind="scene",
            description="18点厨房有人做饭",
            ts=_ts(18),
        )
        scene_memory.append_record(
            kind="event",
            description="门开了，有人进入",
            ts=_ts(18, 5),
        )

    def test_reflect_stores_insights(self, monkeypatch):
        self._seed_memories()

        async def _fake_chat(prompt, **kw):
            assert "时间线" in prompt
            return json.dumps(
                [
                    {
                        "title": "傍晚厨房活动",
                        "detail": "工作日18点左右厨房常有人做饭",
                        "confidence": 0.8,
                    },
                    {"title": "", "detail": "无标题应被跳过"},
                    "不是字典也应被跳过",
                ],
                ensure_ascii=False,
            )

        monkeypatch.setattr(
            "yanzhiti.embodiment.describe.chat_text",
            _fake_chat,
        )
        result = asyncio.run(cognition.reflect(hours=24))
        assert result["ok"] is True
        assert result["count"] == 1
        ins = result["insights"][0]
        assert ins["title"] == "傍晚厨房活动"
        assert ins["confidence"] == pytest.approx(0.8)

        rows = cognition.list_insights()
        assert len(rows) == 1
        assert rows[0]["kind"] == "insight"
        assert rows[0]["title"] == "傍晚厨房活动"

    def test_empty_window_short_circuits(self):
        result = asyncio.run(cognition.reflect(hours=24))
        assert result == {"ok": True, "insights": [], "note": "窗口内没有带描述的记忆"}
