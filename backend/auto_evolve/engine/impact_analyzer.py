# -*- coding: utf-8 -*-
"""变更影响分析器（Impact Analyzer）—— 修改前自动分析影响范围。

当 RSI 要修改某个文件/符号时，自动分析：
1. 谁导入了这个模块？直接和间接依赖者
2. 哪些测试覆盖了这个模块？
3. 修改后哪些基准测试用例可能受影响？
4. 风险等级评估（低/中/高/致命）

产出：ImpactReport，RSI 可以据此决定：
- 风险"致命" → 拒绝修改，要求蓝绿部署 + 全量 12 门
- 风险"高" → 要求运行相关测试 + 基准测试
- 风险"中" → 要求运行快速检查
- 风险"低" → 允许直接修改
"""
from __future__ import annotations

import ast
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.impact_analyzer")


@dataclass
class ImpactReport:
    """变更影响分析报告。"""

    file_path: str
    symbol: str                          # 被修改的符号（可以是文件级别）
    risk_level: str                      # low / medium / high / critical
    direct_importers: list[str] = field(default_factory=list)     # 直接导入此模块的文件
    indirect_importers: list[str] = field(default_factory=list)     # 间接依赖者
    covering_tests: list[str] = field(default_factory=list)        # 覆盖此模块的测试
    affected_benchmarks: list[str] = field(default_factory=list)   # 可能受影响的基准测试
    reason: str = ""                     # 风险等级判定理由

    def to_dict(self) -> dict[str, Any]:
        return {
            "file_path": self.file_path,
            "symbol": self.symbol,
            "risk_level": self.risk_level,
            "direct_importers_count": len(self.direct_importers),
            "indirect_importers_count": len(self.indirect_importers),
            "covering_tests_count": len(self.covering_tests),
            "affected_benchmarks_count": len(self.affected_benchmarks),
            "direct_importers": self.direct_importers[:10],
            "covering_tests": self.covering_tests[:10],
            "affected_benchmarks": self.affected_benchmarks[:10],
            "reason": self.reason,
        }


class ImpactAnalyzer:
    """变更影响分析器。

    使用方法::

        from auto_evolve.engine.impact_analyzer import ImpactAnalyzer

        analyzer = ImpactAnalyzer(project_root="/path/to/project")
        report = analyzer.analyze(
            file_path="auto_evolve/engine/store.py",
            symbol="JsonlStore.append",
        )
        print(f"风险等级: {report.risk_level}")
        print(f"直接依赖者: {len(report.direct_importers)}")
        print(f"覆盖测试: {len(report.covering_tests)}")
    """

    # 高风险目录（修改需要全量验证）
    HIGH_RISK_DIRS = [
        "auto_evolve/engine/rsi_loop.py",
        "auto_evolve/engine/llm_rsi.py",
        "auto_evolve/engine/source_evolution.py",
        "auto_evolve/engine/invariants.py",
        "auto_evolve/engine/config.py",
    ]

    def __init__(self, project_root: str = ".") -> None:
        self.project_root = Path(project_root)
        self._import_cache: dict[str, list[str]] = {}

    def analyze(
        self,
        file_path: str,
        symbol: Optional[str] = None,
    ) -> ImpactReport:
        """分析修改某个文件/符号的影响范围。

        Args:
            file_path: 被修改的文件路径（相对于项目根）
            symbol: 被修改的符号名（可选）

        Returns:
            ImpactReport
        """
        # 1. 找直接导入者
        direct = self._find_direct_importers(file_path)

        # 2. 找间接依赖者（导入直接依赖者的文件）
        indirect = self._find_indirect_importers(direct)

        # 3. 找覆盖测试
        tests = self._find_covering_tests(file_path, symbol)

        # 4. 找受影响的基准测试
        benchmarks = self._find_affected_benchmarks(file_path)

        # 5. 判定风险等级
        risk, reason = self._assess_risk(
            file_path, direct, indirect, tests, benchmarks,
        )

        return ImpactReport(
            file_path=file_path,
            symbol=symbol or "(file-level)",
            risk_level=risk,
            direct_importers=direct,
            indirect_importers=indirect,
            covering_tests=tests,
            affected_benchmarks=benchmarks,
            reason=reason,
        )

    def _find_direct_importers(self, file_path: str) -> list[str]:
        """找到直接导入此模块的文件。"""
        if file_path in self._import_cache:
            return self._import_cache[file_path]

        # 将文件路径转换为模块路径
        module_path = file_path.replace("/", ".").replace("\\", ".").replace(".py", "")
        short_name = file_path.split("/")[-1].replace(".py", "")

        importers: list[str] = []
        # 只搜索关键目录，不遍历整个项目
        search_dirs = [
            self.project_root / "auto_evolve" / "engine",
            self.project_root / "tests" / "unit" / "auto_evolve",
            self.project_root / "src" / "yanzhiti",
        ]

        for search_dir in search_dirs:
            if not search_dir.exists():
                continue
            for py_file in search_dir.glob("*.py"):
                rel = str(py_file.relative_to(self.project_root)).replace("\\", "/")
                if rel == file_path:
                    continue
                if "__pycache__" in rel:
                    continue
                try:
                    content = py_file.read_text(encoding="utf-8")
                    if module_path in content or f"from .{short_name}" in content or f"import {short_name}" in content:
                        importers.append(rel)
                except Exception:
                    continue

        self._import_cache[file_path] = importers
        return importers

    def _find_indirect_importers(self, direct_importers: list[str]) -> list[str]:
        """找到间接依赖者（二级依赖）。"""
        indirect: set[str] = set()
        for imp in direct_importers:
            sub_importers = self._find_direct_importers(imp)
            for si in sub_importers:
                if si not in direct_importers:
                    indirect.add(si)
        return sorted(indirect)

    def _find_covering_tests(
        self,
        file_path: str,
        symbol: Optional[str] = None,
    ) -> list[str]:
        """找到覆盖此模块/符号的测试文件。"""
        short_name = file_path.split("/")[-1].replace(".py", "")
        test_patterns = [
            f"test_{short_name}",
            short_name,  # 测试文件可能直接引用模块名
        ]

        tests: list[str] = []
        test_dirs = [
            self.project_root / "tests" / "unit" / "auto_evolve",
            self.project_root / "auto_evolve" / "engine" / "tests",
        ]

        for test_dir in test_dirs:
            if not test_dir.exists():
                continue
            for test_file in test_dir.glob("test_*.py"):
                try:
                    content = test_file.read_text(encoding="utf-8")
                    if short_name in content:
                        rel = str(test_file.relative_to(self.project_root)).replace("\\", "/")
                        tests.append(rel)
                except Exception:
                    continue

        return tests

    def _find_affected_benchmarks(self, file_path: str) -> list[str]:
        """找到可能受影响的基准测试用例。"""
        from .evo_benchmark import EvolutionBenchmark
        bench = EvolutionBenchmark(str(self.project_root))

        # 文件名匹配
        file_name = file_path.split("/")[-1].replace(".py", "")
        affected: list[str] = []

        for case in bench.cases:
            # 语法检查用例直接按文件名匹配
            if case.category == "syntax" and file_name in case.description:
                affected.append(case.case_id)
            # 功能/集成用例按分类匹配
            elif case.category == file_name:
                affected.append(case.case_id)
            elif case.test_file and file_name in case.test_file:
                affected.append(case.case_id)

        return affected

    def _assess_risk(
        self,
        file_path: str,
        direct: list[str],
        indirect: list[str],
        tests: list[str],
        benchmarks: list[str],
    ) -> tuple[str, str]:
        """判定风险等级。

        Returns:
            (risk_level, reason)
        """
        # 致命：在高风险目录中
        for high_risk in self.HIGH_RISK_DIRS:
            if high_risk in file_path:
                return "critical", f"文件在高风险目录中: {high_risk}"

        # 高：被 5+ 个文件直接依赖
        if len(direct) >= 5:
            return "high", f"被 {len(direct)} 个文件直接依赖"

        # 高：没有测试覆盖
        if len(tests) == 0 and len(direct) >= 2:
            return "high", f"被 {len(direct)} 个文件依赖但无测试覆盖"

        # 中：有 2-4 个依赖者
        if len(direct) >= 2:
            return "medium", f"被 {len(direct)} 个文件依赖"

        # 中：有间接依赖者
        if len(indirect) >= 3:
            return "medium", f"有 {len(indirect)} 个间接依赖者"

        # 低：只有 0-1 个依赖者
        return "low", f"仅 {len(direct)} 个直接依赖者, {len(indirect)} 个间接依赖者"
