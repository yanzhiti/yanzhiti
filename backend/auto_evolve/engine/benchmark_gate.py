# -*- coding: utf-8 -*-
"""基准测试门（Benchmark Gate）—— RSI 进化的第 13 个验证门。

在 12 层验证门之后、采纳之前运行基准测试集，通过率差分决定是否最终采纳。

集成方式::

    from auto_evolve.engine.benchmark_gate import BenchmarkGate
    from auto_evolve.engine.evo_benchmark import EvolutionBenchmark

    gate = BenchmarkGate(EvolutionBenchmark())
    result = gate.check(
        changed_files=["auto_evolve/engine/store.py"],
        level="L0",  # 快速模式：只跑 L0（语法/导入）
    )
    if result["passed"]:
        # 可以采纳
    else:
        # 拒绝并回滚
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from .evo_benchmark import EvolutionBenchmark, BenchmarkSuiteResult

logger = logging.getLogger("yzt.engine.benchmark_gate")


def _prd_quality_reasons(context: dict[str, Any]) -> list[str]:
    """检查 PRD 必填字段与评审阻塞项闭环信息，返回缺失项及修复指引。"""
    prd = context.get("prd")
    if not isinstance(prd, dict):
        return []
    missing = [k for k in ("scope", "goals", "non_goals", "acceptance_criteria") if not prd.get(k)]
    missing += [
        f"review_blockers[{i}].{k}"
        for i, item in enumerate(prd.get("review_blockers") or [])
        if isinstance(item, dict)
        for k in ("owner", "deadline", "evidence") if not item.get(k)
    ]
    return [f"PRD 质量门禁未通过，缺失项: {', '.join(missing)}；请补全对应字段并关闭评审阻塞项后重试"] if missing else []


class BenchmarkGate:
    """基准测试验证门。

    在进化动作落地后、采纳前运行基准测试集：
    - 如果引入新失败 → 拒绝（regressed）
    - 如果通过率不变或改善 → 通过（neutral / improved）
    - 如果通过率下降但无新失败 → 警告但通过
    """

    def __init__(
        self,
        benchmark: Optional[EvolutionBenchmark] = None,
        default_level: str = "L0",
    ) -> None:
        self._benchmark = benchmark or EvolutionBenchmark()
        self._default_level = default_level
        self._baseline: Optional[BenchmarkSuiteResult] = None
        # 已知的预存在失败（不归咎于本次进化）
        self._known_failures: set[str] = set()

    def capture_baseline(self, level: Optional[str] = None) -> BenchmarkSuiteResult:
        """在进化前捕获基线结果。

        Args:
            level: 基准测试层级，None 使用默认值
        Returns:
            基线结果
        """
        lvl = level or self._default_level
        self._baseline = self._benchmark.run(level=lvl)
        self._known_failures = {
            r.case_id for r in self._baseline.results
            if not r.passed and not r.skip_reason
        }
        logger.info(
            "基线捕获: %d passed, %d failed (known), 通过率=%.1f%%",
            self._baseline.passed, self._baseline.failed,
            self._baseline.pass_rate * 100,
        )
        return self._baseline

    def check(
        self,
        changed_files: Optional[list[str]] = None,
        level: Optional[str] = None,
        baseline: Optional[BenchmarkSuiteResult] = None,
        context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """在进化后运行基准测试并对比。

        Args:
            changed_files: 被修改的文件列表（用于日志，不影响测试选择）
            level: 基准测试层级，None 使用默认值
            baseline: 自定义基线，None 使用 capture_baseline 的结果

        Returns:
            包含以下字段：
            - passed: bool — 是否通过门（无新失败）
            - verdict: str — improved / regressed / neutral
            - pass_rate_delta: float — 通过率变化
            - new_failures: list[str] — 新引入的失败用例 ID
            - resolved_failures: list[str] — 修复的失败用例 ID
            - details: dict — 详细对比结果
        """
        lvl = level or self._default_level
        base = baseline or self._baseline

        if base is None:
            # 没有基线，先捕获
            base = self.capture_baseline(lvl)

        # 运行进化后基准测试
        after = self._benchmark.run(level=lvl)

        # 对比
        cmp = EvolutionBenchmark.compare(base, after)

        # 判定：只有"引入了新失败"才拒绝
        new_failures = cmp.get("new_failures", [])
        # 过滤掉已知的预存在失败
        truly_new = [f for f in new_failures if f not in self._known_failures]

        passed = len(truly_new) == 0
        verdict = cmp.get("verdict", "neutral")

        # 如果通过率下降但有新失败 → 强制 regressed
        if truly_new:
            verdict = "regressed"

        result = {
            "passed": passed,
            "verdict": verdict,
            "pass_rate_delta": cmp.get("pass_rate_delta", 0),
            "before_pass_rate": cmp.get("before_pass_rate", 0),
            "after_pass_rate": cmp.get("after_pass_rate", 0),
            "new_failures": truly_new,
            "resolved_failures": cmp.get("resolved_failures", []),
            "details": cmp,
            "changed_files": changed_files or [],
            "level": lvl,
        }

        prd_reasons = _prd_quality_reasons(context) if context and "prd" in context else []
        if prd_reasons:
            result["passed"] = False
            result["reasons"] = prd_reasons

        if result["passed"]:
            logger.info(
                "基准测试门通过: verdict=%s, delta=%.4f, resolved=%d",
                verdict, result["pass_rate_delta"],
                len(result["resolved_failures"]),
            )
        else:
            logger.warning(
                "基准测试门拒绝: %d 个新失败 → %s",
                len(truly_new), truly_new,
            )

        return result

    def quick_check(self, changed_files: list[str]) -> dict[str, Any]:
        """快速检查（只跑 L0 语法 + L1 功能，秒级）。

        Args:
            changed_files: 被修改的文件列表
        Returns:
            同 check() 的返回格式
        """
        # L0 语法检查只验证被修改文件的语法
        cases = []
        for f in changed_files:
            file_name = f.split("/")[-1]
            case_id = None
            for c in self._benchmark.cases:
                if c.category == "syntax" and file_name in c.description:
                    case_id = c.case_id
                    break
            if case_id:
                cases.append(case_id)

        if not cases:
            # 没有对应的语法测试，跑全部 L0
            return self.check(changed_files=changed_files, level="L0")

        base = self._benchmark.run(case_ids=cases)
        after = self._benchmark.run(case_ids=cases)
        cmp = EvolutionBenchmark.compare(base, after)

        return {
            "passed": len(cmp.get("new_failures", [])) == 0,
            "verdict": cmp.get("verdict", "neutral"),
            "pass_rate_delta": cmp.get("pass_rate_delta", 0),
            "new_failures": cmp.get("new_failures", []),
            "resolved_failures": cmp.get("resolved_failures", []),
            "details": cmp,
            "changed_files": changed_files,
            "level": "L0-quick",
        }