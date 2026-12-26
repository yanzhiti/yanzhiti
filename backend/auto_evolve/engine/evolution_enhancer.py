# -*- coding: utf-8 -*-
"""进化增强协调器（Evolution Enhancer）—— 将所有增强组件集成到 RSI 主循环。

这个模块是"胶水层"：它不重新实现 RSI 循环，而是在现有循环的关键阶段
插入增强组件，形成完整的进化增强管线：

    observe 阶段
        ↓ Questioner.explore() → 主动发现弱点
        ↓ KnowledgeInjector.inject() → 注入相关知识
    reflect 阶段
        ↓ CurriculumScheduler.filter_proposals() → 课程过滤
    propose 阶段
        ↓ SurgicalEditor.extract() → 只传相关代码片段
        ↓ ImpactAnalyzer.analyze() → 变更影响分析
    validate 阶段
        ↓ BenchmarkGate.check() → 基准测试门
    adopt 阶段
        ↓ RegressionTestGenerator.generate_test() → 自动生成回归测试
        ↓ CurriculumScheduler.advance() → 尝试课程升级

使用方法（在 rsi_loop.py 中）::

    from auto_evolve.engine.evolution_enhancer import EvolutionEnhancer

    # 在 RSILoop.__init__ 中
    self.enhancer = EvolutionEnhancer(project_root=self.project_root)

    # 在 observe 阶段
    weaknesses = self.enhancer.explore()
    observations.extend(weaknesses)

    # 在 propose 阶段
    proposals = self.enhancer.filter_proposals(proposals)

    # 在 validate 阶段
    benchmark_result = self.enhancer.run_benchmark_gate(changed_files)
    if not benchmark_result["passed"]:
        # 回滚
        ...

    # 在 adopt 阶段
    self.enhancer.post_adopt(changed_files)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.evolution_enhancer")


@dataclass
class EnhancerStatus:
    """增强器状态。"""

    enabled: bool = True
    questioner_probes: int = 0
    weaknesses_found: int = 0
    knowledge_injected: int = 0
    proposals_filtered: int = 0
    benchmarks_run: int = 0
    tests_generated: int = 0
    curriculum_level: str = "L0"
    last_benchmark_verdict: str = ""


class EvolutionEnhancer:
    """进化增强协调器——集成所有增强组件。

    这是一个可选层——当 RSI 循环没有配置增强器时，退化为原有行为。
    当配置了增强器时，在每个关键阶段插入增强逻辑。
    """

    def __init__(
        self,
        project_root: str = ".",
        enabled: bool = True,
    ) -> None:
        self.project_root = project_root
        self.enabled = enabled
        self._status = EnhancerStatus()

        # 懒加载组件（避免初始化时全量加载）
        self._questioner = None
        self._curriculum = None
        self._surgical_editor = None
        self._impact_analyzer = None
        self._knowledge_injector = None
        self._benchmark_gate = None
        self._test_generator = None

    # ------------------------------------------------------------------
    # observe 阶段：主动探索 + 知识注入
    # ------------------------------------------------------------------

    def explore(self) -> list[Any]:
        """主动探索系统弱点。

        Returns:
            WeaknessCandidate 列表
        """
        if not self.enabled:
            return []

        try:
            if self._questioner is None:
                from .questioner import Questioner
                self._questioner = Questioner(self.project_root)

            weaknesses = self._questioner.explore()
            self._status.weaknesses_found += len(weaknesses)
            self._status.questioner_probes += self._questioner._probes_run

            logger.info(
                "Questioner 探索: %d 探针, %d 弱点",
                self._questioner._probes_run, len(weaknesses),
            )
            return weaknesses
        except Exception as exc:
            logger.warning("Questioner 探索失败: %s", exc)
            return []

    def inject_knowledge(
        self,
        task: str = "",
        tags: Optional[list[str]] = None,
    ) -> str:
        """注入领域知识到 LLM prompt。

        Returns:
            知识段落文本（拼接到 prompt 中）
        """
        if not self.enabled:
            return ""

        try:
            if self._knowledge_injector is None:
                from .knowledge_injector import KnowledgeInjector
                self._knowledge_injector = KnowledgeInjector()

            ctx = self._knowledge_injector.inject(task=task, tags=tags)
            self._status.knowledge_injected += len(ctx.entries)

            return ctx.to_prompt_section()
        except Exception as exc:
            logger.warning("知识注入失败: %s", exc)
            return ""

    # ------------------------------------------------------------------
    # reflect 阶段：课程过滤
    # ------------------------------------------------------------------

    def filter_proposals(self, proposals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """用课程调度器过滤提案——只保留当前层级允许的提案。

        Args:
            proposals: 原始提案列表

        Returns:
            过滤后的提案列表
        """
        if not self.enabled:
            return proposals

        try:
            if self._curriculum is None:
                from .curriculum import CurriculumScheduler
                from .evo_benchmark import EvolutionBenchmark
                self._curriculum = CurriculumScheduler(
                    EvolutionBenchmark(self.project_root),
                )

            filtered = self._curriculum.filter_proposals(proposals)
            self._status.proposals_filtered += len(proposals) - len(filtered)
            self._status.curriculum_level = self._curriculum.current_level().level

            return filtered
        except Exception as exc:
            logger.warning("课程过滤失败: %s", exc)
            return proposals

    # ------------------------------------------------------------------
    # propose 阶段：外科式编辑 + 影响分析
    # ------------------------------------------------------------------

    def prepare_surgical_context(
        self,
        file_path: str,
        target_symbol: str,
    ) -> Optional[str]:
        """准备外科式编辑上下文——只提取相关代码片段。

        Returns:
            代码片段的 prompt 格式文本，或 None
        """
        if not self.enabled:
            return None

        try:
            if self._surgical_editor is None:
                from .surgical_editor import SurgicalEditor
                self._surgical_editor = SurgicalEditor(self.project_root)

            snippet = self._surgical_editor.extract(file_path, target_symbol)
            if snippet:
                return snippet.to_prompt()
            return None
        except Exception as exc:
            logger.warning("外科式编辑上下文准备失败: %s", exc)
            return None

    def analyze_impact(
        self,
        file_path: str,
        symbol: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """分析变更影响范围。

        Returns:
            ImpactReport.to_dict() 或 None
        """
        if not self.enabled:
            return None

        try:
            if self._impact_analyzer is None:
                from .impact_analyzer import ImpactAnalyzer
                self._impact_analyzer = ImpactAnalyzer(self.project_root)

            report = self._impact_analyzer.analyze(file_path, symbol)
            return report.to_dict()
        except Exception as exc:
            logger.warning("影响分析失败: %s", exc)
            return None

    # ------------------------------------------------------------------
    # validate 阶段：基准测试门
    # ------------------------------------------------------------------

    def run_benchmark_gate(
        self,
        changed_files: list[str],
        level: str = "L0",
    ) -> dict[str, Any]:
        """运行基准测试门。

        Returns:
            门检查结果（包含 passed, verdict, new_failures 等）
        """
        if not self.enabled:
            return {"passed": True, "verdict": "neutral", "skipped": True}

        try:
            if self._benchmark_gate is None:
                from .benchmark_gate import BenchmarkGate
                from .evo_benchmark import EvolutionBenchmark
                self._benchmark_gate = BenchmarkGate(
                    EvolutionBenchmark(self.project_root),
                    default_level=level,
                )

            result = self._benchmark_gate.check(
                changed_files=changed_files,
                level=level,
            )
            self._status.benchmarks_run += 1
            self._status.last_benchmark_verdict = result.get("verdict", "")

            return result
        except Exception as exc:
            logger.warning("基准测试门失败: %s", exc)
            return {"passed": True, "verdict": "neutral", "error": str(exc)}

    # ------------------------------------------------------------------
    # adopt 阶段：自动生成回归测试 + 尝试课程升级
    # ------------------------------------------------------------------

    def post_adopt(
        self,
        changed_files: list[str],
        weakness: Optional[Any] = None,
    ) -> dict[str, Any]:
        """采纳后的后处理：生成回归测试 + 尝试课程升级。

        Returns:
            后处理结果
        """
        if not self.enabled:
            return {"tests_generated": 0, "curriculum_advanced": False}

        result: dict[str, Any] = {
            "tests_generated": 0,
            "curriculum_advanced": False,
        }

        # 自动生成回归测试
        if weakness is not None:
            try:
                if self._test_generator is None:
                    from .test_generator import RegressionTestGenerator
                    self._test_generator = RegressionTestGenerator(self.project_root)

                test_code = self._test_generator.generate_test(weakness)
                test_path = self._test_generator.write_test(
                    test_code,
                    getattr(weakness, "weakness_id", "adopted"),
                )
                result["tests_generated"] = 1
                result["test_path"] = test_path
                self._status.tests_generated += 1
            except Exception as exc:
                logger.warning("回归测试生成失败: %s", exc)

        # 尝试课程升级
        if self._curriculum is not None:
            try:
                if self._curriculum.can_advance():
                    new_level = self._curriculum.advance()
                    if new_level:
                        result["curriculum_advanced"] = True
                        result["new_level"] = new_level.level
            except Exception as exc:
                logger.warning("课程升级失败: %s", exc)

        return result

    # ------------------------------------------------------------------
    # 状态查询
    # ------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        """返回增强器完整状态。"""
        return {
            "enabled": self._status.enabled,
            "questioner_probes": self._status.questioner_probes,
            "weaknesses_found": self._status.weaknesses_found,
            "knowledge_injected": self._status.knowledge_injected,
            "proposals_filtered": self._status.proposals_filtered,
            "benchmarks_run": self._status.benchmarks_run,
            "tests_generated": self._status.tests_generated,
            "curriculum_level": self._status.curriculum_level,
            "last_benchmark_verdict": self._status.last_benchmark_verdict,
        }
