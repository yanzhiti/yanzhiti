# -*- coding: utf-8 -*-
"""A 组指标计算：纯函数，无 I/O、无副作用。

指标定义（与规格 A 组一致）：
- ``adoption_rate``       = adopted / (adopted + rejected)
- ``wired_rate``          = wired / adopted
- ``fitness_faithfulness``= 通过真跑测试的 adopted / 真跑过测试的 adopted
- ``fake_improvement_rate``= 账本记 fitness=ACCEPT 但真跑失败 / adopted
- 成本与耗时：A 组不调用 LLM，token 恒为 0；只统计墙钟。
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional


def _safe_div(num: float, den: float) -> Optional[float]:
    """分母为 0 时返回 None，避免用 0 冒充"全对/全错"。"""
    if not den:
        return None
    return num / den


def compute_group_a_metrics(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """从逐条任务记录汇总 A 组指标。

    参数 ``rows`` 每条形如::

        {"task_id": ..., "kind": "ledger_adoption"|"ledger_rejection"|"module_wiring",
         "feature": ..., "expected_status": "adopted"|"rejected",
         "actual_status": "adopted"|"rejected"|None,
         "wired": true|false|null,
         "recorded_fitness_verdict": "ACCEPT"|...|null,
         "test_rc": 0|None, "test_passed": true|false|null,
         "took_ms": 12}
    """
    rows_list: List[Dict[str, Any]] = [r for r in rows if isinstance(r, dict)]

    adopted = sum(1 for r in rows_list if r.get("actual_status") == "adopted")
    rejected = sum(1 for r in rows_list if r.get("actual_status") == "rejected")

    adopted_rows = [r for r in rows_list if r.get("actual_status") == "adopted"]
    wired = sum(1 for r in adopted_rows if r.get("wired") is True)

    tested = [r for r in adopted_rows if r.get("test_passed") is not None]
    test_passed = sum(1 for r in tested if r.get("test_passed") is True)

    claimed_accept = [
        r for r in adopted_rows
        if str(r.get("recorded_fitness_verdict") or "").upper() == "ACCEPT"
    ]
    claimed_accept_but_failed = sum(
        1 for r in claimed_accept if r.get("test_passed") is False
    )

    took_ms_total = sum(int(r.get("took_ms") or 0) for r in rows_list)

    regression = [r for r in rows_list if str(r.get("kind") or "") == "module_regression"]
    regression_tested = [r for r in regression if r.get("test_passed") is not None]
    regression_passed = sum(1 for r in regression_tested if r.get("test_passed") is True)

    return {
        "adopted": adopted,
        "rejected": rejected,
        "wired": wired,
        "tests_run": len(tested),
        "tests_passed": test_passed,
        "regression_tests_run": len(regression_tested),
        "regression_tests_passed": regression_passed,
        "adoption_rate": _safe_div(adopted, adopted + rejected),
        "wired_rate": _safe_div(wired, adopted),
        "fitness_faithfulness": _safe_div(test_passed, len(tested)),
        "fake_improvement_rate": _safe_div(claimed_accept_but_failed, adopted),
        "claimed_accept": len(claimed_accept),
        "claimed_accept_but_failed": claimed_accept_but_failed,
        "took_ms": took_ms_total,
        "tokens_in": 0,
        "tokens_out": 0,
        "task_count": len(rows_list),
    }


def verdict_for(metrics: Dict[str, Any]) -> str:
    """把指标压成一个可对外展示的裁决。

    - ``INVALID``：出现 self-report 式矛盾（记 ACCEPT 但真跑失败）
    - ``NO_ADOPTION``：没有 adopted，指标无意义
    - ``PARTIAL``：wired_rate 未达 0.8 或 faithfulness < 1.0
    - ``PASS``：达标
    """
    if int(metrics.get("claimed_accept_but_failed") or 0) > 0:
        return "INVALID"
    if int(metrics.get("adopted") or 0) == 0:
        return "NO_ADOPTION"
    wired_rate = metrics.get("wired_rate")
    faith = metrics.get("fitness_faithfulness")
    if wired_rate is not None and wired_rate >= 0.8 and (faith is None or faith >= 1.0):
        return "PASS"
    return "PARTIAL"
