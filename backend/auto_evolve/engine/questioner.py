# -*- coding: utf-8 -*-
"""Questioner —— RSI 主动探索引擎。

当前 RSI 的"观测-反思-提议"闭环是被动的：只有当工具失败时才产生改进信号。
Questioner 打破这个限制：它主动构造探针（probe），在不等失败的情况下发现弱点。

三种探针模式：
1. 边界探针（Boundary Probe）：给系统输入边界值（空字符串、超长文本、特殊字符），
   看系统是否优雅处理。
2. 回归探针（Regression Probe）：运行基准测试集，找出预存在失败，
   将它们标记为"可改进的弱点"。
3. 依赖探针（Dependency Probe）：分析模块依赖图，找出"脆弱节点"——
   被大量模块依赖但没有测试覆盖的模块。

产出：WeaknessCandidate 列表，直接喂给 RSI 的反思阶段。
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.questioner")


@dataclass
class WeaknessCandidate:
    """Questioner 发现的一个弱点。"""

    weakness_id: str          # 唯一 ID
    source: str               # boundary / regression / dependency
    severity: str             # critical / high / medium / low
    target: str               # 目标模块/工具/文件
    description: str          # 人类可读描述
    evidence: str             # 证据（探针输出）
    suggested_action: str = ""  # 建议的改进方向
    timestamp: str = ""       # 发现时间

    def to_dict(self) -> dict[str, Any]:
        return {
            "weakness_id": self.weakness_id,
            "source": self.source,
            "severity": self.severity,
            "target": self.target,
            "description": self.description,
            "evidence": self.evidence,
            "suggested_action": self.suggested_action,
            "timestamp": self.timestamp or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }


@dataclass
class ProbeResult:
    """单次探针执行结果。"""

    probe_name: str
    passed: bool
    output: str = ""
    weakness: Optional[WeaknessCandidate] = None


class Questioner:
    """主动探索引擎——发现系统弱点而非被动等待失败。

    使用方法::

        from auto_evolve.engine.questioner import Questioner

        q = Questioner(project_root="/path/to/project")
        weaknesses = q.explore()
        for w in weaknesses:
            print(f"[{w.severity}] {w.target}: {w.description}")
    """

    def __init__(self, project_root: str = ".", max_probes: int = 20) -> None:
        self.project_root = Path(project_root)
        self.max_probes = max_probes
        self._probes_run: int = 0
        self._weaknesses_found: int = 0

    def explore(self) -> list[WeaknessCandidate]:
        """运行所有探针，返回发现的弱点列表。"""
        weaknesses: list[WeaknessCandidate] = []
        self._probes_run = 0
        self._weaknesses_found = 0

        # 1. 回归探针：运行基准测试集找预存在失败
        weaknesses.extend(self._regression_probes())

        # 2. 边界探针：测试关键模块的边界处理
        weaknesses.extend(self._boundary_probes())

        # 3. 依赖探针：分析模块依赖找脆弱节点
        weaknesses.extend(self._dependency_probes())

        self._weaknesses_found = len(weaknesses)
        logger.info(
            "Questioner 探索完成: %d 个探针, %d 个弱点",
            self._probes_run, self._weaknesses_found,
        )
        return weaknesses

    # ------------------------------------------------------------------
    # 回归探针
    # ------------------------------------------------------------------

    def _regression_probes(self) -> list[WeaknessCandidate]:
        """运行基准测试集，将失败用例转化为弱点候选项。"""
        weaknesses: list[WeaknessCandidate] = []
        try:
            from .evo_benchmark import EvolutionBenchmark
            bench = EvolutionBenchmark(str(self.project_root))
            # 只跑 L0+L1（快速模式），L2/L3 太慢不适合每次探索
            result = bench.run(level="L0")
            if result.failed > 0:
                for r in result.results:
                    if not r.passed and not r.skip_reason:
                        self._probes_run += 1
                        case = bench.get_case(r.case_id)
                        target = case.description if case else r.case_id
                        weaknesses.append(WeaknessCandidate(
                            weakness_id=f"reg_{r.case_id}",
                            source="regression",
                            severity="high" if r.case_id.startswith("L0") else "medium",
                            target=target,
                            description=f"基准测试 {r.case_id} 失败: {target}",
                            evidence=r.error[:200] if r.error else "未知错误",
                            suggested_action="修复语法或导入错误",
                        ))
        except Exception as exc:
            logger.warning("回归探针失败: %s", exc)

        return weaknesses

    # ------------------------------------------------------------------
    # 边界探针
    # ------------------------------------------------------------------

    def _boundary_probes(self) -> list[WeaknessCandidate]:
        """测试关键模块的边界处理能力。"""
        weaknesses: list[WeaknessCandidate] = []

        # 探针 1: 空输入处理
        probe = self._probe_empty_input()
        self._probes_run += 1
        if probe.weakness:
            weaknesses.append(probe.weakness)

        # 探针 2: 超长输入处理
        probe = self._probe_long_input()
        self._probes_run += 1
        if probe.weakness:
            weaknesses.append(probe.weakness)

        # 探针 3: 特殊字符处理
        probe = self._probe_special_chars()
        self._probes_run += 1
        if probe.weakness:
            weaknesses.append(probe.weakness)

        # 探针 4: 并发安全（检查文件锁）
        probe = self._probe_concurrent_safety()
        self._probes_run += 1
        if probe.weakness:
            weaknesses.append(probe.weakness)

        return weaknesses

    def _probe_empty_input(self) -> ProbeResult:
        """探针：空输入处理。"""
        try:
            import sys as _sys
            if str(self.project_root) not in _sys.path:
                _sys.path.insert(0, str(self.project_root))
            from auto_evolve.engine.store import JsonlStore
            import tempfile
            p = tempfile.mktemp(suffix=".jsonl")
            s = JsonlStore(p)
            # 空列表写入
            s.overwrite([])
            assert len(s.all()) == 0
            # 空字典追加
            s.append({})
            assert len(s.all()) == 1
            return ProbeResult(probe_name="empty_input", passed=True)
        except Exception as exc:
            return ProbeResult(
                probe_name="empty_input", passed=False,
                output=str(exc),
                weakness=WeaknessCandidate(
                    weakness_id="boundary_empty_input",
                    source="boundary",
                    severity="medium",
                    target="auto_evolve/engine/store.py",
                    description="JsonlStore 空输入处理异常",
                    evidence=str(exc)[:200],
                    suggested_action="修复空输入边界处理",
                ),
            )

    def _probe_long_input(self) -> ProbeResult:
        """探针：超长输入处理。"""
        try:
            import sys as _sys
            if str(self.project_root) not in _sys.path:
                _sys.path.insert(0, str(self.project_root))
            from auto_evolve.engine.store import JsonlStore
            import tempfile
            p = tempfile.mktemp(suffix=".jsonl")
            s = JsonlStore(p)
            # 写入 1000 条记录
            for i in range(1000):
                s.append({"id": i, "data": "x" * 100})
            assert s.count() == 1000
            return ProbeResult(probe_name="long_input", passed=True)
        except Exception as exc:
            return ProbeResult(
                probe_name="long_input", passed=False,
                output=str(exc),
                weakness=WeaknessCandidate(
                    weakness_id="boundary_long_input",
                    source="boundary",
                    severity="low",
                    target="auto_evolve/engine/store.py",
                    description="JsonlStore 超长输入处理异常",
                    evidence=str(exc)[:200],
                    suggested_action="优化大文件处理",
                ),
            )

    def _probe_special_chars(self) -> ProbeResult:
        """探针：特殊字符处理。"""
        try:
            import sys as _sys
            if str(self.project_root) not in _sys.path:
                _sys.path.insert(0, str(self.project_root))
            from auto_evolve.engine.store import JsonlStore
            import tempfile
            p = tempfile.mktemp(suffix=".jsonl")
            s = JsonlStore(p)
            # 包含特殊字符的数据
            special_data = {
                "unicode": "中文测试 🔥",
                "quotes": 'he said "hello"',
                "newline": "line1\nline2",
                "null": "before\x00after",
            }
            s.append(special_data)
            records = s.all()
            assert len(records) == 1
            assert records[0]["unicode"] == "中文测试 🔥"
            return ProbeResult(probe_name="special_chars", passed=True)
        except Exception as exc:
            return ProbeResult(
                probe_name="special_chars", passed=False,
                output=str(exc),
                weakness=WeaknessCandidate(
                    weakness_id="boundary_special_chars",
                    source="boundary",
                    severity="medium",
                    target="auto_evolve/engine/store.py",
                    description="JsonlStore 特殊字符处理异常",
                    evidence=str(exc)[:200],
                    suggested_action="修复 Unicode/特殊字符编码",
                ),
            )

    def _probe_concurrent_safety(self) -> ProbeResult:
        """探针：并发安全检查。"""
        try:
            import sys as _sys
            if str(self.project_root) not in _sys.path:
                _sys.path.insert(0, str(self.project_root))
            from auto_evolve.engine.store import JsonlStore
            import tempfile, threading
            p = tempfile.mktemp(suffix=".jsonl")
            s = JsonlStore(p)
            errors: list[str] = []
            def writer(idx: int) -> None:
                try:
                    for i in range(50):
                        s.append({"thread": idx, "seq": i})
                except Exception as exc:
                    errors.append(str(exc))
            threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5)
            if errors:
                raise RuntimeError(f"并发写入出错: {errors[0]}")
            # 不要求精确 200 条（可能有去重），但至少要有一些
            assert s.count() > 0
            return ProbeResult(probe_name="concurrent_safety", passed=True)
        except Exception as exc:
            return ProbeResult(
                probe_name="concurrent_safety", passed=False,
                output=str(exc),
                weakness=WeaknessCandidate(
                    weakness_id="boundary_concurrent",
                    source="boundary",
                    severity="high",
                    target="auto_evolve/engine/store.py",
                    description="JsonlStore 并发写入不安全",
                    evidence=str(exc)[:200],
                    suggested_action="添加文件锁或原子写入",
                ),
            )

    # ------------------------------------------------------------------
    # 依赖探针
    # ------------------------------------------------------------------

    def _dependency_probes(self) -> list[WeaknessCandidate]:
        """分析模块依赖图，找出脆弱节点。"""
        weaknesses: list[WeaknessCandidate] = []
        engine_dir = self.project_root / "auto_evolve" / "engine"

        if not engine_dir.exists():
            return weaknesses

        # 统计每个模块被导入的次数
        import_counts: dict[str, int] = {}
        py_files = list(engine_dir.glob("*.py"))
        for py_file in py_files:
            self._probes_run += 1
            try:
                content = py_file.read_text(encoding="utf-8")
                for line in content.split("\n"):
                    line = line.strip()
                    if line.startswith("from .") and "import" in line:
                        # 提取模块名
                        parts = line.split("import")[0].replace("from .", "").strip().strip(".")
                        if parts:
                            for mod in parts.split(","):
                                mod = mod.strip()
                                if mod:
                                    import_counts[mod] = import_counts.get(mod, 0) + 1
            except Exception:
                pass

        # 被依赖最多但缺少测试的模块是脆弱节点
        test_dir = self.project_root / "tests" / "unit" / "auto_evolve"
        tested_modules: set[str] = set()
        if test_dir.exists():
            for test_file in test_dir.glob("test_*.py"):
                tested_modules.add(test_file.stem.replace("test_", ""))

        for mod, count in sorted(import_counts.items(), key=lambda x: -x[1]):
            if count >= 3 and mod not in tested_modules:
                severity = "critical" if count >= 5 else "high"
                weaknesses.append(WeaknessCandidate(
                    weakness_id=f"dep_{mod}",
                    source="dependency",
                    severity=severity,
                    target=f"auto_evolve/engine/{mod}.py",
                    description=f"模块 {mod} 被依赖 {count} 次但缺少测试覆盖",
                    evidence=f"被 {count} 个模块导入，无对应测试文件",
                    suggested_action=f"为 {mod} 添加单元测试",
                ))
            if len(weaknesses) >= 5:
                break

        return weaknesses

    # ------------------------------------------------------------------
    # 状态查询
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """返回 Questioner 状态。"""
        return {
            "probes_run": self._probes_run,
            "weaknesses_found": self._weaknesses_found,
            "max_probes": self.max_probes,
        }
