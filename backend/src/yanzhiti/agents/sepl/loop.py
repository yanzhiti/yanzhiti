# -*- coding: utf-8 -*-
"""SEPL 进化循环 - 闭环进化控制器

从 Autogenesis 进化循环移植的闭环控制模块。

完整进化链:
    Reflect → Select → Improve → Evaluate → Commit

支持:
- 完整的进化循环执行
- 每步验证保证安全性
- 回滚到历史版本
- 进化历史查询
"""
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .operators import (
    ReflectOperator,
    SelectOperator,
    ImproveOperator,
    EvaluateOperator,
    CommitOperator,
    RollbackOperator,
    EvolutionTrace,
)


@dataclass
class EvolutionResult:
    """进化结果

    属性:
        success: 进化是否成功
        new_version: 新版本号（成功时）
        traces: 完整的操作追踪链
        evaluation_scores: 评估分数
        rollback_version: 如果失败，回滚版本号
        error: 错误信息（失败时）
    """

    success: bool
    new_version: Optional[str]
    traces: List[EvolutionTrace]
    evaluation_scores: Dict[str, float]
    rollback_version: Optional[str] = None
    error: Optional[str] = None


class SEPLEvolutionLoop:
    """SEPL 闭环进化控制器

    职责:
    - 编排完整的进化循环: Reflect → Select → Improve → Evaluate → Commit
    - 每步执行前进行验证，确保安全性
    - 提供回滚能力
    - 记录完整的进化历史
    """

    def __init__(
        self,
        reflect_op: Optional[ReflectOperator] = None,
        select_op: Optional[SelectOperator] = None,
        improve_op: Optional[ImproveOperator] = None,
        evaluate_op: Optional[EvaluateOperator] = None,
        commit_op: Optional[CommitOperator] = None,
        rollback_op: Optional[RollbackOperator] = None,
    ) -> None:
        """初始化进化循环"""
        self.reflect_op = reflect_op or ReflectOperator()
        self.select_op = select_op or SelectOperator()
        self.improve_op = improve_op or ImproveOperator()
        self.evaluate_op = evaluate_op or EvaluateOperator()
        self.commit_op = commit_op or CommitOperator()
        self.rollback_op = rollback_op or RollbackOperator()
        self.traces: List[EvolutionTrace] = []

    def evolve(
        self,
        failure_context: Dict[str, Any],
        candidates: List[Dict[str, Any]],
        validation_set: List[Dict[str, Any]],
        current_version: str,
        **kwargs,
    ) -> EvolutionResult:
        """执行完整的进化循环: Reflect → Select → Improve → Evaluate → Commit"""
        traces: List[EvolutionTrace] = []

        try:
            # 1. Reflect: 分析失败原因
            if not self.reflect_op.validate(failure_context=failure_context):
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores={},
                    error="Reflect 验证失败：无效的失败上下文",
                )
            analysis = self.reflect_op.execute(failure_context=failure_context)
            traces.extend(self.reflect_op.traces)

            # 2. Select: 选择可进化变量
            if not self.select_op.validate(candidates=candidates):
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores={},
                    error="Select 验证失败：无候选变量",
                )
            selected = self.select_op.execute(candidates=candidates, analysis=analysis)
            if not selected:
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores={},
                    error="Select 未选择任何变量",
                )

            # 3. Improve: 生成改进版本
            if not self.improve_op.validate(
                resource=selected[0], improvement_plan=analysis
            ):
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores={},
                    error="Improve 验证失败：无效的改进计划",
                )
            improved = self.improve_op.execute(
                resource=selected[0], improvement_plan=analysis
            )
            traces.extend(self.improve_op.traces)

            # 4. Evaluate: 评估候选版本
            if not self.evaluate_op.validate(
                candidate=improved, validation_set=validation_set
            ):
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores={},
                    error="Evaluate 验证失败：无效的验证集",
                )
            scores = self.evaluate_op.execute(
                candidate=improved, validation_set=validation_set
            )
            traces.extend(self.evaluate_op.traces)

            # 5. Commit: 提交新版本
            if not self.commit_op.validate(
                resource=improved, parent_version=current_version
            ):
                return EvolutionResult(
                    success=False,
                    new_version=None,
                    traces=traces,
                    evaluation_scores=scores,
                    error="Commit 验证失败：无效的提交",
                )
            new_version = self.commit_op.execute(
                resource=improved,
                parent_version=current_version,
                commit_message=f"Auto-evolved: {analysis.get('hypothesis', '')}",
                evaluation_scores=scores,
            )
            traces.extend(self.commit_op.traces)

            self.traces.extend(traces)

            return EvolutionResult(
                success=True,
                new_version=new_version,
                traces=traces,
                evaluation_scores=scores,
            )

        except Exception as e:  # pylint: disable=broad-except
            return EvolutionResult(
                success=False,
                new_version=None,
                traces=traces,
                evaluation_scores={},
                error=str(e),
            )

    def rollback(self, resource_name: str, target_version: str) -> bool:
        """回滚到指定版本"""
        return self.rollback_op.execute(
            resource_name=resource_name, target_version=target_version
        )

    def get_evolution_history(self) -> List[EvolutionTrace]:
        """获取进化历史"""
        return self.traces
