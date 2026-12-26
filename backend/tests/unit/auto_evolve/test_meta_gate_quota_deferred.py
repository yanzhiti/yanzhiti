# -*- coding: utf-8 -*-
"""元进化门配额延迟消耗机制测试。

背景：evaluate() 在门检查时即写入 "evaluated" 消耗日配额，但后续门
(3.x/5.9/fitness) 可能失败导致配额浪费——实测今日 8 次配额全部浪费在
失败尝试上，V9 无法落地。

修复设计（配额延迟消耗）：
- evaluate() 只写 "attempted"（信息记录，不计数）
- 新增 consume_quota() 在进化成功落地后调用，写 "evaluated"（计数）
- _check_rate_limit() 仍只统计 "evaluated" → 失败尝试不消耗配额
"""
import json
import time
from pathlib import Path

import pytest

from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate


@pytest.fixture()
def gate(tmp_path: Path) -> MetaEvolutionGate:
    """带独立历史文件的门实例。"""
    return MetaEvolutionGate(
        str(tmp_path),
        history_path=str(tmp_path / "meta_history.jsonl"),
        min_interval_sec=0,
        max_per_day=2,
    )


SIMPLE_CODE = "def hello() -> int:\n    return 42\n"


class TestEvaluateWritesAttempted:
    """evaluate() 应写 attempted 而非 evaluated。"""

    def test_evaluate_writes_attempted_not_evaluated(self, gate, tmp_path):
        res = gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert res.passed
        history = gate.load_history()
        assert len(history) == 1
        assert history[0]["status"] == "attempted"

    def test_evaluate_does_not_count_toward_rate_limit(self, gate):
        """evaluate() 通过但不 consume → 日配额不消耗。"""
        # max_per_day=2, 连续 evaluate 3 次都应通过（attempted 不计数）
        for _ in range(3):
            res = gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
            assert res.passed, "attempted 不应消耗配额，第3次也应通过"


class TestConsumeQuota:
    """consume_quota() 应写 evaluated 并计入配额。"""

    def test_consume_quota_writes_evaluated(self, gate):
        gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        gate.consume_quota("auto_evolve/engine/evo_state.py")
        history = gate.load_history()
        statuses = [e["status"] for e in history]
        assert "attempted" in statuses
        assert "evaluated" in statuses

    def test_consume_quota_counts_toward_daily_limit(self, gate):
        """consume_quota 后日配额才消耗。"""
        # max_per_day=2
        gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        gate.consume_quota("auto_evolve/engine/evo_state.py")
        gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        gate.consume_quota("auto_evolve/engine/evo_state.py")
        # 第3次 evaluate 应被 M-RATE-LIMIT 拦截（2次已消耗）
        res = gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert not res.passed
        assert res.rule_id == "M-RATE-LIMIT"

    def test_failed_attempt_then_retry_still_passes(self, gate):
        """失败尝试（evaluate 未 consume）后重试应通过。"""
        # 模拟：evaluate 通过但进化失败（未 consume_quota）
        res1 = gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert res1.passed
        # 不 consume_quota（模拟失败）
        # 重试
        res2 = gate.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert res2.passed, "失败尝试不消耗配额，重试应通过"


class TestRateLimitStillEnforced:
    """配额延迟消耗后速率限制仍正确执行。"""

    def test_min_interval_checked_against_evaluated_only(self, tmp_path):
        """min_interval 只看 evaluated，不看 attempted。"""
        g = MetaEvolutionGate(
            str(tmp_path),
            history_path=str(tmp_path / "h.jsonl"),
            min_interval_sec=3600,
            max_per_day=10,
        )
        # evaluate 通过（写 attempted），不 consume
        res1 = g.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert res1.passed
        # 立即再次 evaluate 应通过（attempted 不触发 min_interval）
        res2 = g.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert res2.passed

    def test_min_interval_blocks_after_consume(self, tmp_path):
        """consume 后 min_interval 生效。"""
        g = MetaEvolutionGate(
            str(tmp_path),
            history_path=str(tmp_path / "h.jsonl"),
            min_interval_sec=3600,
            max_per_day=10,
        )
        g.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        g.consume_quota("auto_evolve/engine/evo_state.py")
        res = g.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert not res.passed
        assert res.rule_id == "M-RATE-LIMIT"

    def test_existing_evaluated_history_still_counts(self, tmp_path):
        """已有的 evaluated 历史记录仍被计数（向后兼容）。"""
        hist = tmp_path / "h.jsonl"
        # 写入2条旧格式 evaluated 记录
        with open(hist, "w", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "status": "evaluated",
                                "file": "a.py"}) + "\n")
            f.write(json.dumps({"ts": time.time(), "status": "evaluated",
                                "file": "b.py"}) + "\n")
        g = MetaEvolutionGate(
            str(tmp_path), history_path=str(hist),
            min_interval_sec=0, max_per_day=2,
        )
        res = g.evaluate("auto_evolve/engine/evo_state.py", SIMPLE_CODE)
        assert not res.passed
        assert "已达上限" in res.reason