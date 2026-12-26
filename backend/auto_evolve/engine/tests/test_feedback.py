# -*- coding: utf-8 -*-
"""feedback.py TDD 测试 — 反馈闭环。

8类22方法:
  TestFeedbackRecord(4): 默认值、自定义值、add_failure_cause、effectiveness属性
  TestFeedbackLoopInit(1): 初始化创建store
  TestApplyAction(1): 记录到_all
  TestToolFeedback(4): 成功记录、失败记录到_all+_neg、去重跳过、error字段
  TestUserRating(3): 正常记录、负评分写入_neg、正评分不写_neg
  TestCompactionLoss(3): 有丢失返回权重、无丢失返回0、记录到_all+_neg
  TestNegativesStats(3): negatives返回、stats计数、stats负率
  TestHelperFunctions(3): sample_fingerprint、compute_similarity、persist_action
"""
from __future__ import annotations

import os
import tempfile
from unittest.mock import MagicMock, patch

import pytest

from auto_evolve.engine.feedback import (
    ACTION_HISTORY,
    ACTION_HISTORY_PATH,
    FeedbackLoop,
    FeedbackRecord,
    compute_similarity,
    persist_action,
    sample_fingerprint,
)


# ── 辅助：每个测试前清理模块级全局状态 ───────────────────
@pytest.fixture(autouse=True)
def _clean_globals():
    """每个测试前清理 ACTION_HISTORY。"""
    ACTION_HISTORY.clear()
    saved_path = ACTION_HISTORY_PATH
    # 不直接修改 ACTION_HISTORY_PATH（模块级），用完后恢复
    yield
    ACTION_HISTORY.clear()


# ── 辅助：mock FeedbackLoop 的 JsonlStore ─────────────────
def _mock_feedback_loop():
    """创建 FeedbackLoop 并替换其 store 为 mock。"""
    with patch("auto_evolve.engine.feedback.engine_config") as mock_cfg, \
         patch("auto_evolve.engine.feedback.JsonlStore") as MockStore:
        mock_cfg.return_value.data_dir = "/tmp/test"
        mock_cfg.return_value.negative_rating_threshold = 3.0
        all_store = MagicMock()
        neg_store = MagicMock()
        all_store.all.return_value = []
        all_store.count.return_value = 0
        all_store.filter.return_value = []
        all_store.append.return_value = True
        neg_store.all.return_value = []
        neg_store.count.return_value = 0
        neg_store.append.return_value = True

        def side_effect(path):
            if "feedback.jsonl" in path:
                return all_store
            if "negatives.jsonl" in path:
                return neg_store
            return MagicMock()

        MockStore.side_effect = side_effect
        fl = FeedbackLoop()
        return fl, all_store, neg_store


# ── FeedbackRecord ────────────────────────────────────────
class TestFeedbackRecord:
    """FeedbackRecord 数据类。"""

    def test_defaults(self):
        """默认值：kind=D1, rating=3.0, effectiveness_score=3.0。"""
        rec = FeedbackRecord()
        assert rec.kind == "D1"
        assert rec.rating == 3.0
        assert rec.effectiveness_score == 3.0
        assert rec.meta == {}

    def test_custom_values(self):
        """自定义值正确赋值。"""
        rec = FeedbackRecord(
            kind="A1", session_id="s1", tool_name="t1",
            target_tool="tt", rating=5.0, comment="good",
        )
        assert rec.kind == "A1"
        assert rec.session_id == "s1"
        assert rec.tool_name == "t1"
        assert rec.target_tool == "tt"
        assert rec.rating == 5.0
        assert rec.comment == "good"

    def test_add_failure_cause(self):
        """add_failure_cause 追加到 meta._failure_causes。"""
        rec = FeedbackRecord()
        rec.add_failure_cause("timeout")
        rec.add_failure_cause("parse_error")
        assert rec.meta["_failure_causes"] == ["timeout", "parse_error"]

    def test_effectiveness_property(self):
        """effectiveness 属性基于 ACTION_HISTORY。"""
        rec = FeedbackRecord(target_tool="t", trace_id_or_error_hash="h",
                             action_type="a", param_hash="p")
        # 未在 ACTION_HISTORY 中 → 0.0
        assert rec.effectiveness == 0.0
        # 加入 ACTION_HISTORY → 1.0
        ACTION_HISTORY["t:h:a:p"] = True
        assert rec.effectiveness == 1.0


# ── FeedbackLoop 初始化 ──────────────────────────────────
class TestFeedbackLoopInit:
    """FeedbackLoop 构造函数。"""

    def test_creates_stores(self):
        """初始化创建 _all 和 _neg store。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        assert fl._all is all_store
        assert fl._neg is neg_store


# ── apply_action ──────────────────────────────────────────
class TestApplyAction:
    """FeedbackLoop.apply_action。"""

    def test_records_to_all(self):
        """apply_action 记录到 _all store。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.apply_action("tool_a", "trace1", "retry", "ph1")
        all_store.append.assert_called_once()
        rec = all_store.append.call_args[0][0]
        assert rec["kind"] == "D1"
        assert rec["target_tool"] == "tool_a"
        assert rec["action_type"] == "retry"


# ── tool_feedback ─────────────────────────────────────────
class TestToolFeedback:
    """FeedbackLoop.tool_feedback。"""

    def test_success_recorded(self):
        """成功反馈记录到 _all，不写 _neg。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.tool_feedback("tool_a", success=True, session_id="s1", turn_id="t1")
        all_store.append.assert_called_once()
        neg_store.append.assert_not_called()
        rec = all_store.append.call_args[0][0]
        assert rec["rating"] == 1.0
        assert rec["meta"]["success"] is True

    def test_failure_recorded_to_all_and_neg(self):
        """失败反馈记录到 _all 和 _neg。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.tool_feedback("tool_b", success=False, session_id="s2", turn_id="t2")
        all_store.append.assert_called_once()
        neg_store.append.assert_called_once()
        rec = all_store.append.call_args[0][0]
        assert rec["rating"] == 0.0
        assert rec["meta"]["success"] is False

    def test_dedup_skips(self):
        """重复反馈去重跳过。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.tool_feedback("tool_a", success=True, session_id="s1", turn_id="t1")
        # 第二次相同调用应跳过
        fl.tool_feedback("tool_a", success=True, session_id="s1", turn_id="t1")
        assert all_store.append.call_count == 1

    def test_with_error(self):
        """带 error 字段记录。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.tool_feedback("tool_c", success=False, error="timeout")
        rec = all_store.append.call_args[0][0]
        assert rec["meta"]["error"] == "timeout"


# ── user_rating ───────────────────────────────────────────
class TestUserRating:
    """FeedbackLoop.user_rating。"""

    def test_normal_rating(self):
        """正常评分记录到 _all。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.user_rating(rating=4.0, session_id="s1")
        all_store.append.assert_called_once()
        rec = all_store.append.call_args[0][0]
        assert rec["kind"] == "A1"
        assert rec["rating"] == 4.0

    def test_negative_rating_writes_neg(self):
        """负评分（≤阈值）写入 _neg。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.user_rating(rating=2.0, session_id="s1")
        neg_store.append.assert_called_once()

    def test_positive_rating_no_neg(self):
        """正评分不写 _neg。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.user_rating(rating=5.0, session_id="s1")
        neg_store.append.assert_not_called()


# ── compaction_loss ───────────────────────────────────────
class TestCompactionLoss:
    """FeedbackLoop.compaction_loss。"""

    def test_with_loss(self):
        """有丢失返回权重 = len(lost)。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        weight = fl.compaction_loss("sess1", ["marker_a", "marker_b"])
        assert weight == 2.0
        all_store.append.assert_called_once()
        neg_store.append.assert_called_once()

    def test_no_loss(self):
        """无丢失返回 0.0。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        weight = fl.compaction_loss("sess1", [])
        assert weight == 0.0
        all_store.append.assert_not_called()

    def test_records_in_both_stores(self):
        """丢失记录同时写入 _all 和 _neg。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        fl.compaction_loss("sess1", ["m1"])
        rec = all_store.append.call_args[0][0]
        assert rec["tool_name"] == "compaction"
        assert rec["meta"]["lost"] == ["m1"]


# ── negatives / stats ─────────────────────────────────────
class TestNegativesStats:
    """FeedbackLoop.negatives 和 stats。"""

    def test_negatives_returns_all(self):
        """negatives 返回 _neg.all()。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        neg_store.all.return_value = [{"kind": "D1", "rating": 0.0}]
        result = fl.negatives()
        assert len(result) == 1

    def test_stats_counts(self):
        """stats 返回正确计数。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        all_store.count.return_value = 10
        neg_store.count.return_value = 3
        # filter 返回空列表（简化）
        all_store.filter.return_value = []
        stats = fl.stats()
        assert stats["total"] == 10
        assert stats["negatives"] == 3

    def test_stats_negative_rate(self):
        """stats 计算负率。"""
        fl, all_store, neg_store = _mock_feedback_loop()
        all_store.count.return_value = 100
        neg_store.count.return_value = 25
        all_store.filter.return_value = []
        stats = fl.stats()
        assert stats["negative_rate"] == 0.25


# ── 辅助函数 ─────────────────────────────────────────────
class TestHelperFunctions:
    """sample_fingerprint / compute_similarity / persist_action。"""

    def test_sample_fingerprint(self):
        """sample_fingerprint 返回 (hash[:12], 12)。"""
        fp, length = sample_fingerprint("test proposal")
        assert len(fp) == 12
        assert length == 12

    def test_compute_similarity_same(self):
        """相同指纹相似度 = 1.0。"""
        fp, _ = sample_fingerprint("same")
        sim = compute_similarity(fp, fp)
        assert abs(sim - 1.0) < 0.01

    def test_persist_action(self):
        """persist_action 写入 ACTION_HISTORY。"""
        persist_action("tool", "trace", "action", "param")
        key = "tool:trace:action:param"
        assert ACTION_HISTORY.get(key) is True