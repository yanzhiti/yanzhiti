# -*- coding: utf-8 -*-
"""熔断分类 P0 回归测试。

事故背景：``EvolutionEngine.record_cycle_outcome`` 里 ``if pseudo_info ... else``
的 else 挂错对象——即使本轮 ``adopted>0``（成功采纳），只要没有 pseudo_improvement
字段，也会被强制改判 ``_cb_success=False + INFRASTRUCTURE``。连续 3 次成功采纳
就会触发 CircuitBreaker 熔断，锁死进化器 3600 秒。

本测试用 TDD 锁定：
1. 纯分类器对成功/跳过/基础设施失败的分类正确；
2. 生产调用路径 ``record_cycle_outcome`` 接的是真实熔断器，成功轮不累计失败；
3. 变异对照：基础设施失败仍必须触发熔断（排除"永远不熔断"的假绿）。
"""
from __future__ import annotations

import pytest

from auto_evolve.engine.evolution_governance import (
    EvolutionCircuitBreaker,
    FailureCategory,
    classify_circuit_result,
)
from auto_evolve.engine.orchestrator import EvolutionEngine


class _NoopDashboard:
    """只替掉观测面板（不参与断言）；熔断/分类走真实实现。"""

    def record(self, **kwargs):
        pass

    def check_health(self):
        pass


class _NoopEvoLogger:
    def log(self, entry):
        pass


def _engine_with_real_breaker() -> EvolutionEngine:
    """绕过重量级 __init__，装配真实熔断器 + 真实 record_cycle_outcome。"""
    eng = object.__new__(EvolutionEngine)
    eng.govern_circuit = EvolutionCircuitBreaker()
    eng.dashboard = _NoopDashboard()
    eng.govern_logger = _NoopEvoLogger()
    return eng


def test_success_round_classifies_as_success():
    ok, cat = classify_circuit_result(adopted=2, is_error=False, phase="done")
    assert ok is True
    assert cat is None


def test_success_round_with_pseudo_info_stays_success():
    ok, cat = classify_circuit_result(
        adopted=1,
        is_error=False,
        phase="done",
        pseudo_improvement={"is_pseudo": False, "confidence": 0.1},
    )
    assert ok is True
    assert cat is None


def test_no_adoption_without_error_is_parse_not_infrastructure():
    ok, cat = classify_circuit_result(adopted=0, is_error=False, phase="evaluated")
    assert ok is False
    assert cat is FailureCategory.PARSE


def test_validation_rejected_is_skipped():
    ok, cat = classify_circuit_result(
        adopted=0,
        is_error=False,
        phase="evaluated",
        failure_classification={"category": "validation_rejected"},
    )
    assert ok is False
    assert cat is FailureCategory.SKIPPED


def test_pseudo_improvement_is_skipped():
    ok, cat = classify_circuit_result(
        adopted=0,
        is_error=False,
        phase="evaluated",
        pseudo_improvement={"is_pseudo": True, "confidence": 0.9},
    )
    assert ok is False
    assert cat is FailureCategory.SKIPPED


def test_real_infrastructure_error_still_trips():
    """变异对照：确认分类器不是"永远不熔断"的假绿。"""
    ok, cat = classify_circuit_result(adopted=0, is_error=True, phase="error")
    assert ok is False
    assert cat is FailureCategory.INFRASTRUCTURE


def test_three_successful_cycles_do_not_trip_breaker():
    """生产路径接线：真实 record_cycle_outcome → 真实 CircuitBreaker。"""
    eng = _engine_with_real_breaker()
    for i in range(3):
        eng.record_cycle_outcome({
            "round": i + 1,
            "adopted": ["auto_evolve/engine/sample.py"],
            "phase": "done",
            "improvement_score": 0.4,
        })
    state = eng.govern_circuit.get_state()
    assert state["state"] == "closed", state
    assert state["consecutive_failures"] == 0, state
    assert state["total_successes"] == 3, state


def test_three_real_infra_cycles_do_trip_breaker():
    """非真空绿：同一生产路径下，真基础设施失败仍触发熔断。"""
    eng = _engine_with_real_breaker()
    for i in range(3):
        eng.record_cycle_outcome({
            "round": i + 1,
            "adopted": [],
            "phase": "error",
            "error": "LLM endpoint timeout",
        })
    state = eng.govern_circuit.get_state()
    assert state["state"] == "open", state
    # _trip() 触发后会清零 consecutive_failures，故用原因而非计数断言。
    assert state["last_failure_reason"] == "consecutive_failures", state
