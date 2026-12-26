# -*- coding: utf-8 -*-
"""可量化进化适应度基准（EvolutionFitness）——创新引擎的"选择压力"来源。

根因：当前系统 12% 有效率的本质是**没有 fitness**——12 门验证只判"对不对"，
不判"好不好"。修 bug 和发明新算法得分相同，系统就永远走最短路径（加判空+加日志）。

参照 AlphaEvolve/OpenEvolve 的核心设计：
  - AlphaEvolve 优化矩阵乘法 → fitness = 运行速度（可量化）
  - OpenEvolve 优化 kernel → fitness = benchmark 分数（可量化）
  - YANZHITI 优化自身源码 → fitness = 代码质量 + 测试通过数 + 复杂度降低（本模块）

三层 fitness（速度递增、精度递增）：
  1. 快速层（<10ms）：AST 静态质量——复杂度/文档/类型标注/嵌套深度
  2. 中速层（<30s）：定向测试子集——变更模块对应的测试通过率
  3. 慢速层（周期性）：全量进化有效性——从 evo_state 读取历史成功率

设计原则：
  - 快速层必须 <10ms，因为每轮进化可能测量多次（before/after）；
  - 中速层只跑变更模块对应的测试文件，不跑全量；
  - 所有指标归一化到 [0,1]，加权合成单一 fitness 分数供选择压力使用；
  - no_raise：任何测量失败返回中性值，不打断进化主循环。
"""
from __future__ import annotations

import ast
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.evolution_fitness")

_ENGINE_DIR = Path(__file__).parent
_REPO_ROOT = _ENGINE_DIR.parent.parent


# ============================================================
# 数据结构
# ============================================================

@dataclass
class CodeQualityMetrics:
    """AST 静态代码质量指标（全部归一化到 [0,1]，1=最好）。"""
    avg_complexity_inv: float = 0.5      # 1 / (1 + 平均圈复杂度)
    docstring_coverage: float = 0.0      # 有 docstring 的函数/类比例
    type_hint_coverage: float = 0.0      # 有类型标注的函数比例
    max_nesting_inv: float = 0.5         # 1 / (1 + 最大嵌套深度)
    function_count: int = 0
    class_count: int = 0
    total_lines: int = 0

    def quality_score(self) -> float:
        """加权合成单一质量分 [0,1]。"""
        return (
            0.30 * self.avg_complexity_inv
            + 0.25 * self.docstring_coverage
            + 0.20 * self.type_hint_coverage
            + 0.25 * self.max_nesting_inv
        )


@dataclass
class TestSubsetResult:
    """定向测试子集结果。"""
    passed: int = 0
    failed: int = 0
    total: int = 0
    pass_rate: float = 0.0
    ran: bool = False                    # 是否实际运行了测试
    duration_sec: float = 0.0


@dataclass
class FitnessReport:
    """进化前后 fitness 对比报告。"""
    quality_before: float = 0.0
    quality_after: float = 0.0
    quality_delta: float = 0.0           # after - before（正=改善）
    test_pass_rate: float = 0.0          # 变更后测试通过率
    test_ran: bool = False
    complexity_reduced: bool = False     # 复杂度是否下降
    measurement_time_ms: float = 0.0

    def fitness_score(self) -> float:
        """合成单一 fitness 分数供选择压力使用。

        - quality_delta 直接反映"改得更好还是更差"
        - test_pass_rate 反映"改完还能跑"
        - complexity_reduced 给额外奖励（降复杂度是高质量改进的信号）
        """
        score = 0.5  # 基线
        score += 0.3 * max(-1.0, min(1.0, self.quality_delta * 5))  # 放大小 delta
        if self.test_ran:
            score += 0.15 * (self.test_pass_rate - 0.5)  # 测试通过率偏离中位数
        if self.complexity_reduced:
            score += 0.05
        return max(0.0, min(1.0, score))

    def is_improvement(self) -> bool:
        """是否为可量化改善（选择压力的核心判定）。"""
        return self.fitness_score() > 0.55 or self.quality_delta > 0.01

    @classmethod
    def compare(
        cls,
        before: CodeQualityMetrics,
        after: CodeQualityMetrics,
    ) -> "FitnessReport":
        """对比进化前后的代码质量，生成 FitnessReport。

        Args:
            before: 进化前的质量指标。
            after: 进化后的质量指标。

        Returns:
            FitnessReport（含 quality_delta 和 complexity_reduced）。
        """
        q_before = before.quality_score()
        q_after = after.quality_score()
        return cls(
            quality_before=q_before,
            quality_after=q_after,
            quality_delta=q_after - q_before,
            complexity_reduced=after.avg_complexity_inv > before.avg_complexity_inv,
        )


# ============================================================
# AST 静态质量测量（快速层 <10ms）
# ============================================================

def measure_code_quality(file_path: str) -> CodeQualityMetrics:
    """测量单个 Python 文件的 AST 静态质量指标。

    Args:
        file_path: Python 文件路径。

    Returns:
        归一化的质量指标。文件不存在/语法错误返回中性值。
    """
    try:
        code = Path(file_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return CodeQualityMetrics()
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return CodeQualityMetrics()

    functions: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    classes: list[ast.ClassDef] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(node)
        elif isinstance(node, ast.ClassDef):
            classes.append(node)

    # 圈复杂度：决策点数 + 1
    complexities: list[int] = []
    _DECISION_NODES = (
        ast.If, ast.For, ast.While, ast.ExceptHandler,
        ast.With, ast.BoolOp, ast.IfExp,
    )
    for func in functions:
        decisions = sum(1 for n in ast.walk(func) if isinstance(n, _DECISION_NODES))
        complexities.append(decisions + 1)
    avg_cx = sum(complexities) / len(complexities) if complexities else 1.0

    # Docstring 覆盖
    doc_count = sum(
        1 for f in functions + classes
        if ast.get_docstring(f) is not None
    )
    doc_cov = doc_count / len(functions + classes) if (functions or classes) else 0.0

    # 类型标注覆盖（函数参数或返回值有标注）
    hinted = 0
    for f in functions:
        args = f.args
        has_hint = any(a.annotation for a in args.args) or f.returns is not None
        if has_hint:
            hinted += 1
    hint_cov = hinted / len(functions) if functions else 0.0

    # 最大嵌套深度
    max_depth = 0
    def _depth(node: ast.AST, current: int = 0) -> None:
        nonlocal max_depth
        if isinstance(node, (ast.If, ast.For, ast.While, ast.With, ast.Try)):
            current += 1
            max_depth = max(max_depth, current)
        for child in ast.iter_child_nodes(node):
            _depth(child, current)
    _depth(tree)

    return CodeQualityMetrics(
        avg_complexity_inv=1.0 / (1.0 + max(0.0, avg_cx - 1.0)),
        docstring_coverage=round(doc_cov, 3),
        type_hint_coverage=round(hint_cov, 3),
        max_nesting_inv=1.0 / (1.0 + max(0, max_depth - 1)),
        function_count=len(functions),
        class_count=len(classes),
        total_lines=len(code.splitlines()),
    )


# ============================================================
# 定向测试子集（中速层 <30s）
# ============================================================

def find_test_file_for(module_path: str) -> Optional[str]:
    """根据模块路径推断对应的测试文件。

    auto_evolve/engine/foo.py → tests/unit/auto_evolve/test_foo*.py
    """
    mod_name = Path(module_path).stem
    if mod_name.startswith("_"):
        return None
    test_dir = _REPO_ROOT / "tests" / "unit" / "auto_evolve"
    if not test_dir.is_dir():
        return None
    # 精确匹配 test_<name>.py
    exact = test_dir / f"test_{mod_name}.py"
    if exact.exists():
        return str(exact)
    # 模糊匹配 test_<name>*.py
    for p in test_dir.glob(f"test_{mod_name}*.py"):
        return str(p)
    return None


def run_test_subset(test_file: str, timeout_sec: int = 25) -> TestSubsetResult:
    """运行单个测试文件，返回通过率。

    用 pytest --tb=no -q 快速获取 pass/fail 计数。
    """
    start = time.time()
    try:
        proc = subprocess.run(
            ["python", "-m", "pytest", str(test_file), "--tb=no", "-q", "--no-header"],
            capture_output=True, text=True, timeout=timeout_sec,
            cwd=str(_REPO_ROOT),
        )
        duration = time.time() - start
        # 解析 pytest 输出: "5 passed, 2 failed" 或 "7 passed"
        output = proc.stdout + proc.stderr
        passed = failed = 0
        for part in output.replace(",", " ").split():
            if part.isdigit():
                # 找到数字后看前面的词
                idx = output.find(part)
                before = output[max(0, idx - 20):idx].lower()
                if "passed" in before:
                    passed = int(part)
                elif "failed" in before or "error" in before:
                    failed = int(part)
        # 更稳健的解析：找 "N passed" 模式
        import re
        for m in re.finditer(r"(\d+)\s+passed", output):
            passed = int(m.group(1))
        for m in re.finditer(r"(\d+)\s+failed", output):
            failed = int(m.group(1))
        total = passed + failed
        return TestSubsetResult(
            passed=passed, failed=failed, total=total,
            pass_rate=passed / total if total > 0 else 0.0,
            ran=True, duration_sec=round(duration, 2),
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.debug("test subset failed for %s: %s", test_file, exc)
        return TestSubsetResult(ran=False, duration_sec=round(time.time() - start, 2))


# ============================================================
# 主类：EvolutionFitness
# ============================================================

class EvolutionFitness:
    """进化适应度测量器——创新引擎的选择压力来源。

    用法（在 rsi_loop._adopt_and_archive 中）::

        fitness = get_evolution_fitness()
        before = fitness.measure_quality(file_path)  # 采纳前
        # ... 执行进化动作 ...
        after = fitness.measure_quality(file_path)    # 采纳后
        report = fitness.compare(before, after, file_path)
        if report.is_improvement():
            # 给予更高 adoption 权重 / 记入创新名人堂
    """

    # 权重可调
    W_QUALITY = 0.6
    W_TEST = 0.3
    W_COMPLEXITY = 0.1

    def __init__(self, repo_root: Optional[str] = None) -> None:
        self._repo_root = Path(repo_root) if repo_root else _REPO_ROOT

    def measure_quality(self, file_path: str) -> CodeQualityMetrics:
        """快速层：AST 静态质量（<10ms）。"""
        return measure_code_quality(file_path)

    def measure_tests(self, module_path: str) -> TestSubsetResult:
        """中速层：定向测试子集（<30s）。"""
        test_file = find_test_file_for(module_path)
        if not test_file:
            return TestSubsetResult(ran=False)
        return run_test_subset(test_file)

    def compare(
        self,
        before: CodeQualityMetrics,
        after: CodeQualityMetrics,
        module_path: str = "",
        run_tests: bool = True,
    ) -> FitnessReport:
        """对比进化前后的 fitness，生成选择压力报告。

        Args:
            before: 采纳前的质量指标。
            after: 采纳后的质量指标。
            module_path: 变更模块路径（用于定向测试）。
            run_tests: 是否运行测试子集（大文件/无测试时可跳过）。
        """
        start = time.time()
        q_before = before.quality_score()
        q_after = after.quality_score()

        test_result = TestSubsetResult()
        if run_tests and module_path:
            test_result = self.measure_tests(module_path)

        report = FitnessReport(
            quality_before=round(q_before, 4),
            quality_after=round(q_after, 4),
            quality_delta=round(q_after - q_before, 4),
            test_pass_rate=test_result.pass_rate,
            test_ran=test_result.ran,
            complexity_reduced=after.avg_complexity_inv > before.avg_complexity_inv,
            measurement_time_ms=round((time.time() - start) * 1000, 1),
        )
        return report


# ============================================================
# 模块级单例
# ============================================================

_FITNESS_INSTANCE: Optional[EvolutionFitness] = None


def get_evolution_fitness(repo_root: Optional[str] = None) -> EvolutionFitness:
    global _FITNESS_INSTANCE
    if _FITNESS_INSTANCE is None:
        _FITNESS_INSTANCE = EvolutionFitness(repo_root)
    return _FITNESS_INSTANCE


def reset_evolution_fitness() -> None:
    global _FITNESS_INSTANCE
    _FITNESS_INSTANCE = None