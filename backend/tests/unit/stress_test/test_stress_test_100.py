#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""stress_test_100.py 的单元测试。

验证 429 错误帧检测和延迟统计逻辑（洞察100轮重构遗留问题修复）。
"""
import sys
from pathlib import Path

import pytest

# 添加 e2e 目录到 path（stress_test_100.py 位于 e2e/ 根目录）
_E2E_DIR = Path(__file__).resolve().parents[3] / "e2e"
sys.path.insert(0, str(_E2E_DIR))

try:
    from stress_test_100 import (  # noqa: E402
        ChatResult,
        ChatStressTester,
        _is_error_frame,
    )
except ImportError as _exc:  # pragma: no cover - 见 docstring
    # 2027-01-01：``backend/e2e/stress_test_100.py`` 已不存在（全仓搜不到该
    # 模块），本文件此前以 ImportError 直接炸在 collection 阶段，连坐整个
    # tests/unit 无法收集。与 tests/unit/test_wechat_mcp_v2_no_fallthrough.py
    # 同处置：显式 skip 并保留历史，不让陈旧契约静默拖垮测试树。
    pytest.skip(
        f"被测实现 stress_test_100 已不存在（{_exc}）——见本文件 docstring",
        allow_module_level=True,
    )


# ── _is_error_frame ──────────────────────────────────────────────────────────


class TestIsErrorFrame:
    """测试 _is_error_frame 错误帧检测。"""

    def test_normal_text_frame(self):
        """正常文本帧不是错误帧。"""
        payload = '{"content": "你好", "type": "text"}'
        is_err, msg = _is_error_frame(payload)
        assert is_err is False
        assert msg == ""

    def test_error_frame_with_code_message(self):
        """{"error": {"code": "...", "message": "..."}} 是错误帧。"""
        payload = (
            '{"error": {"code": "RateLimitExceededException", '
            '"message": "Quota exceeded"}}'
        )
        is_err, msg = _is_error_frame(payload)
        assert is_err is True
        assert "Quota exceeded" in msg

    def test_error_frame_with_string_error(self):
        """{"error": "some error"} 是错误帧。"""
        payload = '{"error": "something failed"}'
        is_err, msg = _is_error_frame(payload)
        assert is_err is True
        assert "something failed" in msg

    def test_status_failed_frame(self):
        """{"status": "failed"} 是错误帧。"""
        payload = (
            '{"status": "failed", "error": {"code": "X", "message": "Y"}}'
        )
        is_err, msg = _is_error_frame(payload)
        assert is_err is True

    def test_status_completed_frame(self):
        """{"status": "completed"} 不是错误帧。"""
        payload = '{"status": "completed"}'
        is_err, msg = _is_error_frame(payload)
        assert is_err is False

    def test_done_frame(self):
        """[DONE] 不是错误帧。"""
        is_err, msg = _is_error_frame("[DONE]")
        assert is_err is False

    def test_empty_payload(self):
        """空 payload 不是错误帧。"""
        is_err, msg = _is_error_frame("")
        assert is_err is False

    def test_non_json_payload(self):
        """非 JSON 不是错误帧。"""
        is_err, msg = _is_error_frame("not json")
        assert is_err is False

    def test_null_error_field(self):
        """{"error": null} 不是错误帧。"""
        is_err, msg = _is_error_frame('{"error": null}')
        assert is_err is False

    def test_empty_error_dict(self):
        """{"error": {}} 视为错误帧（空 error 对象）。"""
        is_err, msg = _is_error_frame('{"error": {}}')
        assert is_err is True


# ── _record 延迟统计 ──────────────────────────────────────────────────────────


class TestRecordLatency:
    """测试 _record 的延迟统计逻辑：只在成功时记录延迟。"""

    def _make_tester(self):
        """构造一个最小化的 ChatStressTester（不连接网络）。"""
        return ChatStressTester(
            base_url="http://localhost:8665",
            concurrency=1,
        )

    def test_success_records_latency(self):
        """成功请求应记录首字延迟和响应时间。"""
        tester = self._make_tester()
        r = ChatResult(
            round_num=1, case_id="STR-001", session_id="s1",
            status=200, elapsed_ms=3000.0, first_byte_ms=100.0,
            success=True, stream_done=True,
        )
        tester._record(r, "STR-001", 1)
        rep = tester.case_reports["STR-001"]
        assert rep.rounds_success == 1
        assert rep.first_byte_latencies_ms == [100.0]
        assert rep.response_times_ms == [3000.0]

    def test_failed_skips_latency(self):
        """失败请求（含429错误帧）不应记录延迟。"""
        tester = self._make_tester()
        r = ChatResult(
            round_num=1, case_id="STR-004", session_id="s1",
            status=200, elapsed_ms=10000.0, first_byte_ms=50.0,
            success=False, stream_done=True,
            is_error=True, error="RateLimitExceededException: quota exceeded",
        )
        tester._record(r, "STR-004", 1)
        rep = tester.case_reports["STR-004"]
        assert rep.rounds_fail == 1
        assert rep.rounds_success == 0
        assert rep.first_byte_latencies_ms == []
        assert rep.response_times_ms == []

    def test_mixed_success_fail_latency(self):
        """混合成功/失败：只记录成功的延迟。"""
        tester = self._make_tester()
        r_ok = ChatResult(
            round_num=1, case_id="STR-004", session_id="s1",
            status=200, elapsed_ms=3000.0, first_byte_ms=100.0,
            success=True, stream_done=True,
        )
        tester._record(r_ok, "STR-004", 1)
        r_fail = ChatResult(
            round_num=2, case_id="STR-004", session_id="s2",
            status=200, elapsed_ms=15000.0, first_byte_ms=50.0,
            success=False, stream_done=True,
            is_error=True, error="429 quota exceeded",
        )
        tester._record(r_fail, "STR-004", 2)
        rep = tester.case_reports["STR-004"]
        assert rep.rounds_success == 1
        assert rep.rounds_fail == 1
        assert rep.first_byte_latencies_ms == [100.0]
        assert rep.response_times_ms == [3000.0]

    def test_no_first_byte_skips_first_byte_latency(self):
        """first_byte_ms < 0 时不记录首字延迟（但仍记录响应时间如果成功）。"""
        tester = self._make_tester()
        r = ChatResult(
            round_num=1, case_id="STR-001", session_id="s1",
            status=200, elapsed_ms=5000.0, first_byte_ms=-1.0,
            success=True, stream_done=True,
        )
        tester._record(r, "STR-001", 1)
        rep = tester.case_reports["STR-001"]
        assert rep.first_byte_latencies_ms == []
        assert rep.response_times_ms == [5000.0]


# ── cross_talk 检测 ───────────────────────────────────────────────────────────


class TestCrossTalkDetection:
    """测试 STR-004 串话检测在429场景下不误判。"""

    def _make_tester(self):
        return ChatStressTester(
            base_url="http://localhost:8665",
            concurrency=10,
        )

    def test_all_429_errors_no_cross_talk(self):
        """10个并发会话全部429失败，不应判定串话。"""
        tester = self._make_tester()
        for i in range(10):
            r = ChatResult(
                round_num=i + 1, case_id="STR-004",
                session_id=f"str004_0_{i}_abc",
                status=200, elapsed_ms=10000.0, first_byte_ms=50.0,
                success=False, stream_done=True,
                is_error=True, error="429",
                content_hash="d41d8cd98f00",
                content_len=0,
            )
            tester.results.append(r)
            tester._record(r, "STR-004", i + 1)

        for batch in range(2):
            batch_hashes = [
                r.content_hash for r in tester.results
                if r.case_id == "STR-004" and r.success
                and r.content_len > 0
                and f"str004_{batch}_" in r.session_id
            ]
            if batch_hashes and len(set(batch_hashes)) < len(batch_hashes):
                tester.case_reports["STR-004"].cross_talk_detected = True

        assert tester.case_reports["STR-004"].cross_talk_detected is False

    def test_real_cross_talk_detected(self):
        """2个成功会话返回相同内容，应判定串话。"""
        tester = self._make_tester()
        for i in range(2):
            r = ChatResult(
                round_num=i + 1, case_id="STR-004",
                session_id=f"str004_0_{i}_abc",
                status=200, elapsed_ms=3000.0, first_byte_ms=100.0,
                success=True, stream_done=True,
                content_hash="aabbccdd1234",
                content_len=50,
            )
            tester.results.append(r)
            tester._record(r, "STR-004", i + 1)

        for batch in range(2):
            batch_hashes = [
                r.content_hash for r in tester.results
                if r.case_id == "STR-004" and r.success
                and r.content_len > 0
                and f"str004_{batch}_" in r.session_id
            ]
            if batch_hashes and len(set(batch_hashes)) < len(batch_hashes):
                tester.case_reports["STR-004"].cross_talk_detected = True

        assert tester.case_reports["STR-004"].cross_talk_detected is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
