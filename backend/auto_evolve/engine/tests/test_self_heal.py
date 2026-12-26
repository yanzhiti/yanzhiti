# -*- coding: utf-8 -*-
"""self_heal.py TDD 测试 — 失败自愈闭环（FixCandidate + ErrorLedger）。

8类28方法:
  TestFixCandidate(3): 默认值、自定义值、ts自动生成
  TestSignature(5): 基本签名、数字替换N、hex替换H、tool_name前缀、截断80字符
  TestRecord(5): 单次记录不触发、触发阈值产出候选、多次同签名触发、不同签名独立、返回None未触发
  TestReflect(4): 生成候选、root_cause含工具名、confidence随次数上升、候选写入持久化
  TestProposeRemedy(2): 含工具名、空工具名
  TestCandidates(3): 全部候选、仅未采纳、空列表
  TestAdopt(3): 标记已采纳、签名不存在返回False、重写持久化
  TestSummary(3): 空账本、有失败记录、top_signatures排序
"""
from __future__ import annotations

import os

import pytest

from auto_evolve.engine.self_heal import FixCandidate, ErrorLedger


# ── FixCandidate ───────────────────────────────────────────
class TestFixCandidate:
    """FixCandidate 数据类。"""

    def test_defaults(self):
        """默认值：source_negatives=[], confidence=0.0, adopted=False。"""
        cand = FixCandidate(
            failure_signature="sig", root_cause="rc", remedy="fix"
        )
        assert cand.source_negatives == []
        assert cand.confidence == 0.0
        assert cand.adopted is False

    def test_custom_values(self):
        """自定义值正确赋值。"""
        cand = FixCandidate(
            failure_signature="sig",
            root_cause="rc",
            remedy="fix",
            source_negatives=["t1", "t2"],
            confidence=0.8,
            adopted=True,
            ts="2026-01-01T00:00:00",
        )
        assert cand.failure_signature == "sig"
        assert cand.root_cause == "rc"
        assert cand.remedy == "fix"
        assert cand.source_negatives == ["t1", "t2"]
        assert cand.confidence == 0.8
        assert cand.adopted is True

    def test_ts_auto_generated(self):
        """ts 自动生成 ISO 格式。"""
        cand = FixCandidate(
            failure_signature="sig", root_cause="rc", remedy="fix"
        )
        assert cand.ts
        assert "T" in cand.ts


# ── _signature ─────────────────────────────────────────────
class TestSignature:
    """ErrorLedger._signature 静态方法。"""

    def test_basic_signature(self):
        """基本签名生成。"""
        sig = ErrorLedger._signature("timeout error")
        assert "timeout" in sig
        assert "error" in sig

    def test_numbers_replaced(self):
        """数字替换为 N。"""
        sig = ErrorLedger._signature("error 404 not found")
        assert "404" not in sig
        assert "N" in sig

    def test_hex_replaced(self):
        """长hex串替换为 H。"""
        sig = ErrorLedger._signature("id=abcdef01234567 failed")
        # 8+ hex chars should be replaced
        assert "abcdef01" not in sig

    def test_tool_name_prefix(self):
        """tool_name 作为前缀。"""
        sig = ErrorLedger._signature("error", tool_name="mytool")
        assert sig.startswith("mytool:")

    def test_truncation(self):
        """签名截断到 80 字符。"""
        long_error = "x" * 200
        sig = ErrorLedger._signature(long_error)
        assert len(sig) <= 80


# ── record ─────────────────────────────────────────────────
class TestRecord:
    """ErrorLedger.record 记录失败。"""

    def test_single_record_no_trigger(self, tmp_path):
        """单次记录不触发反思。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        result = ledger.record("timeout error")
        assert result is None

    def test_triggers_reflect(self, tmp_path):
        """达到 fail_trigger_count(默认3) 触发反思。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        # 记录3次同签名错误
        ledger.record("timeout error", tool_name="tool_a")
        ledger.record("timeout error", tool_name="tool_a")
        result = ledger.record("timeout error", tool_name="tool_a")
        assert result is not None
        assert isinstance(result, FixCandidate)

    def test_different_signatures_independent(self, tmp_path):
        """不同签名独立计数。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger.record("error type A")
        ledger.record("error type A")
        # 不同签名不会累加
        result = ledger.record("error type B")
        assert result is None

    def test_returns_none_before_threshold(self, tmp_path):
        """阈值前返回 None。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        assert ledger.record("err") is None
        assert ledger.record("err") is None

    def test_record_persists(self, tmp_path):
        """记录持久化到 errors.jsonl。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger.record("test error", tool_name="t")
        items = ledger._store.all()
        assert len(items) == 1
        assert items[0]["error"] == "test error"


# ── reflect ────────────────────────────────────────────────
class TestReflect:
    """ErrorLedger.reflect 反思。"""

    def test_generates_candidate(self, tmp_path):
        """反思生成 FixCandidate。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        # 先记录一些失败
        for _ in range(3):
            ledger.record("conn refused", tool_name="db")
        cand = ledger.reflect("db:conn refused")
        assert isinstance(cand, FixCandidate)
        assert cand.failure_signature == "db:conn refused"

    def test_root_cause_contains_tool(self, tmp_path):
        """root_cause 包含工具名。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        for _ in range(2):
            ledger.record("timeout", tool_name="api_call")
        cand = ledger.reflect("api_call:timeout")
        assert "api_call" in cand.root_cause

    def test_confidence_increases_with_count(self, tmp_path):
        """confidence 随出现次数上升。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        # 2次
        for _ in range(2):
            ledger.record("err", tool_name="t")
        cand2 = ledger.reflect("t:err")
        # 5次
        for _ in range(3):
            ledger.record("err", tool_name="t")
        cand5 = ledger.reflect("t:err")
        assert cand5.confidence > cand2.confidence

    def test_candidate_persisted(self, tmp_path):
        """候选写入 hotfix_candidates.jsonl。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        for _ in range(2):
            ledger.record("err", tool_name="t")
        ledger.reflect("t:err")
        cands = ledger._cand.all()
        assert len(cands) >= 1


# ── _propose_remedy ────────────────────────────────────────
class TestProposeRemedy:
    """ErrorLedger._propose_remedy 静态方法。"""

    def test_contains_tool_name(self):
        """修复建议包含工具名。"""
        remedy = ErrorLedger._propose_remedy("sig", "my_tool")
        assert "my_tool" in remedy

    def test_empty_tool_name(self):
        """空工具名也能生成建议。"""
        remedy = ErrorLedger._propose_remedy("sig", "")
        assert isinstance(remedy, str)
        assert len(remedy) > 0


# ── candidates ─────────────────────────────────────────────
class TestCandidates:
    """ErrorLedger.candidates 候选列表。"""

    def test_all_candidates(self, tmp_path):
        """返回全部候选。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        # 手动添加候选
        ledger._cand.append({"failure_signature": "s1", "adopted": False})
        ledger._cand.append({"failure_signature": "s2", "adopted": True})
        all_c = ledger.candidates()
        assert len(all_c) == 2

    def test_only_unadopted(self, tmp_path):
        """only_unadopted 过滤已采纳。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger._cand.append({"failure_signature": "s1", "adopted": False})
        ledger._cand.append({"failure_signature": "s2", "adopted": True})
        unadopted = ledger.candidates(only_unadopted=True)
        assert len(unadopted) == 1
        assert unadopted[0]["failure_signature"] == "s1"

    def test_empty_list(self, tmp_path):
        """无候选返回空列表。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        assert ledger.candidates() == []


# ── adopt ──────────────────────────────────────────────────
class TestAdopt:
    """ErrorLedger.adopt 标记采纳。"""

    def test_mark_adopted(self, tmp_path):
        """标记候选为已采纳。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger._cand.append({
            "failure_signature": "sig1", "adopted": False, "root_cause": "rc"
        })
        result = ledger.adopt("sig1")
        assert result is True
        unadopted = ledger.candidates(only_unadopted=True)
        assert len(unadopted) == 0

    def test_signature_not_found(self, tmp_path):
        """签名不存在返回 False。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        result = ledger.adopt("nonexistent")
        assert result is False

    def test_persists_after_adopt(self, tmp_path):
        """采纳后持久化更新。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger._cand.append({
            "failure_signature": "sig1", "adopted": False, "root_cause": "rc"
        })
        ledger.adopt("sig1")
        # 重新加载验证
        items = ledger._cand.all()
        assert items[0].get("adopted") is True


# ── summary ────────────────────────────────────────────────
class TestSummary:
    """ErrorLedger.summary 失败账本摘要。"""

    def test_empty_ledger(self, tmp_path):
        """空账本：total=0, distinct=0, open_candidates=0。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        s = ledger.summary()
        assert s["total_failures"] == 0
        assert s["distinct_signatures"] == 0
        assert s["open_candidates"] == 0

    def test_with_failures(self, tmp_path):
        """有失败记录。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        ledger.record("timeout error", tool_name="t1")
        ledger.record("timeout error", tool_name="t1")
        ledger.record("conn refused", tool_name="t2")
        s = ledger.summary()
        assert s["total_failures"] == 3
        assert s["distinct_signatures"] == 2

    def test_top_signatures_sorted(self, tmp_path):
        """top_signatures 按频率降序。"""
        ledger = ErrorLedger(data_dir=str(tmp_path))
        # sig_a 出现3次, sig_b 出现1次
        for _ in range(3):
            ledger.record("error_a", tool_name="ta")
        ledger.record("error_b", tool_name="tb")
        s = ledger.summary()
        top = s["top_signatures"]
        assert len(top) >= 2
        assert top[0][1] >= top[1][1]  # 第一个频次 >= 第二个