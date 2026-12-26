# -*- coding: utf-8 -*-
"""SEPL 进化操作符代数 - 定义 6 种进化操作符.

移植自 Autogenesis 进化操作符系统。

操作符代数链:
    Reflect → Select → Improve → Evaluate → Commit

每个操作符遵循:
1. execute(): 执行进化操作
2. validate(): 验证操作是否有效
3. traces: 操作追踪记录
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from datetime import datetime
from enum import Enum


class EvolutionOperator(str, Enum):
    """进化操作符枚举"""

    REFLECT = "reflect"      # 分析失败原因，生成改进假设
    SELECT = "select"        # 选择可进化变量
    IMPROVE = "improve"      # 应用优化器生成候选版本
    EVALUATE = "evaluate"    # 评估候选版本
    COMMIT = "commit"        # 写入新版本 + 系谱记录
    ROLLBACK = "rollback"    # 回滚到历史版本


@dataclass
class EvolutionTrace:
    """进化操作追踪记录

    属性:
        operator: 执行的操作符类型
        resource_name: 操作的资源名称
        resource_type: 资源类型
        input_state: 输入状态
        output_state: 输出状态
        timestamp: 操作时间戳
        metadata: 附加元数据
        duration_ms: 操作耗时（毫秒）
    """

    operator: EvolutionOperator
    resource_name: str
    resource_type: str
    input_state: Any
    output_state: Any
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)
    duration_ms: float = 0.0


class EvolutionOperatorBase(ABC):
    """进化操作符基类

    所有进化操作符必须实现:
    - execute(): 执行具体的进化操作
    - validate(): 验证操作是否可以执行
    """

    @abstractmethod
    def execute(self, **kwargs) -> Any:
        """执行进化操作"""
        pass

    @abstractmethod
    def validate(self, **kwargs) -> bool:
        """验证操作是否有效"""
        pass


class ReflectOperator(EvolutionOperatorBase):
    """Reflect: 分析失败原因，生成改进假设

    职责:
    - 接收失败上下文（错误信息、执行结果等）
    - 使用 LLM 分析根本原因
    - 生成改进假设和改进目标资源列表
    - 记录操作追踪
    """

    def __init__(self, llm_client: Optional[Any] = None) -> None:
        """初始化 Reflect 操作符

        参数:
            llm_client: LLM 客户端（可选，不配置则返回默认分析）
        """
        self.llm_client = llm_client
        self.traces: List[EvolutionTrace] = []

    def execute(self, failure_context: Dict[str, Any], **kwargs) -> Dict[str, Any]:
        """分析失败并生成改进假设

        参数:
            failure_context: 失败上下文，包含 error/failure_reason、resource_name 等

        返回:
            Dict: 包含 hypothesis（改进假设）、confidence（置信度）、
                  target_resources（目标资源列表）等
        """
        if self.llm_client:
            prompt = self._build_reflect_prompt(failure_context)
            analysis = self.llm_client.generate(prompt)
        else:
            analysis = {
                "hypothesis": "未配置 LLM，无法自动分析",
                "confidence": 0.0,
                "target_resources": [],
            }

        trace = EvolutionTrace(
            operator=EvolutionOperator.REFLECT,
            resource_name=failure_context.get("resource_name", "unknown"),
            resource_type=failure_context.get("resource_type", "unknown"),
            input_state=failure_context,
            output_state=analysis,
        )
        self.traces.append(trace)
        return analysis

    def validate(self, failure_context: Dict[str, Any], **kwargs) -> bool:
        """验证失败上下文是否有效

        要求包含 error 或 failure_reason 字段
        """
        return "error" in failure_context or "failure_reason" in failure_context

    def _build_reflect_prompt(self, context: Dict[str, Any]) -> str:
        """构建 LLM 反思提示词"""
        return f"""分析以下 Agent 执行失败的原因，并生成改进假设：

失败上下文:
{context}

请输出:
1. 根本原因分析
2. 改进假设（针对 Prompt/Tool/Memory 的修改建议）
3. 改进的优先级排序
4. 预期效果评估"""


class SelectOperator(EvolutionOperatorBase):
    """Select: 选择可进化变量（Prompt/Tool/Memory）

    职责:
    - 接收候选变量列表和 Reflect 分析结果
    - 对每个候选变量评分
    - 返回评分超过阈值的变量名称列表
    """

    def execute(
        self,
        candidates: List[Dict[str, Any]],
        analysis: Dict[str, Any],
        **kwargs,
    ) -> List[str]:
        """选择最应该被进化的变量

        参数:
            candidates: 候选变量列表，每个包含 name、evolvable、failure_count 等
            analysis: Reflect 分析结果，包含 target_resources 等

        返回:
            List[str]: 被选中的变量名称列表
        """
        scores = []
        for candidate in candidates:
            score = self._score_candidate(candidate, analysis)
            scores.append((candidate["name"], score))

        scores.sort(key=lambda x: x[1], reverse=True)
        selected = [name for name, score in scores if score > 0.5]
        return selected

    def validate(self, candidates: List[Dict[str, Any]], **kwargs) -> bool:
        """验证候选列表是否有效"""
        return len(candidates) > 0

    def _score_candidate(
        self, candidate: Dict[str, Any], analysis: Dict[str, Any]
    ) -> float:
        """根据分析结果对候选变量评分

        评分规则:
        - 可进化标记: +0.3
        - 匹配分析目标资源: +0.5
        - 有失败历史: +0.2
        """
        score = 0.0
        if candidate.get("evolvable", False):
            score += 0.3
        if candidate.get("name") in analysis.get("target_resources", []):
            score += 0.5
        if candidate.get("failure_count", 0) > 0:
            score += 0.2
        return min(score, 1.0)


class ImproveOperator(EvolutionOperatorBase):
    """Improve: 应用优化器生成候选版本

    职责:
    - 接收待改进的资源和改进计划
    - 调用优化器生成新版本
    - 记录操作追踪
    """

    def __init__(self, optimizer: Optional[Any] = None) -> None:
        """初始化 Improve 操作符

        参数:
            optimizer: 优化器实例（可选）
        """
        self.optimizer = optimizer
        self.traces: List[EvolutionTrace] = []

    def execute(
        self, resource: Any, improvement_plan: Dict[str, Any], **kwargs
    ) -> Any:
        """生成改进后的资源版本

        参数:
            resource: 待改进的资源
            improvement_plan: 改进计划（来自 Reflect 分析结果）

        返回:
            改进后的资源
        """
        if self.optimizer:
            improved = self.optimizer.optimize(resource, improvement_plan)
        else:
            improved = resource

        trace = EvolutionTrace(
            operator=EvolutionOperator.IMPROVE,
            resource_name=getattr(resource, "name", "unknown"),
            resource_type=str(getattr(resource, "resource_type", "unknown")),
            input_state=resource,
            output_state=improved,
        )
        self.traces.append(trace)
        return improved

    def validate(self, resource: Any, improvement_plan: Dict[str, Any], **kwargs) -> bool:
        """验证改进计划是否有效"""
        return improvement_plan is not None and len(improvement_plan) > 0


class EvaluateOperator(EvolutionOperatorBase):
    """Evaluate: 在验证集上评估候选版本

    职责:
    - 接收候选版本和验证集
    - 调用评估器进行评分
    - 返回评估分数
    """

    def __init__(self, evaluator: Optional[Any] = None) -> None:
        """初始化 Evaluate 操作符

        参数:
            evaluator: 评估器实例（可选）
        """
        self.evaluator = evaluator
        self.traces: List[EvolutionTrace] = []

    def execute(
        self, candidate: Any, validation_set: List[Dict[str, Any]], **kwargs
    ) -> Dict[str, float]:
        """评估候选版本

        参数:
            candidate: 候选版本
            validation_set: 验证集

        返回:
            Dict[str, float]: 评估分数（如 accuracy、confidence 等）
        """
        if self.evaluator:
            scores = self.evaluator.evaluate(candidate, validation_set)
        else:
            scores = {"accuracy": 0.0, "confidence": 0.0}

        trace = EvolutionTrace(
            operator=EvolutionOperator.EVALUATE,
            resource_name=getattr(candidate, "name", "unknown"),
            resource_type=str(getattr(candidate, "resource_type", "unknown")),
            input_state=candidate,
            output_state=scores,
        )
        self.traces.append(trace)
        return scores

    def validate(
        self, candidate: Any, validation_set: List[Dict[str, Any]], **kwargs
    ) -> bool:
        """验证验证集是否有效"""
        return validation_set is not None and len(validation_set) > 0


class CommitOperator(EvolutionOperatorBase):
    """Commit: 写入新版本 + 系谱记录 + 回滚支持

    职责:
    - 生成新版本号
    - 通过版本管理器创建版本记录
    - 记录操作追踪
    """

    def __init__(self, version_manager: Optional[Any] = None) -> None:
        """初始化 Commit 操作符

        参数:
            version_manager: 版本管理器实例（可选）
        """
        self.version_manager = version_manager
        self.traces: List[EvolutionTrace] = []

    def execute(
        self,
        resource: Any,
        parent_version: str,
        commit_message: str,
        evaluation_scores: Dict[str, float],
        **kwargs,
    ) -> str:
        """提交新版本

        参数:
            resource: 改进后的资源
            parent_version: 父版本号
            commit_message: 提交说明
            evaluation_scores: 评估分数

        返回:
            str: 新版本号
        """
        new_version = f"{parent_version}-v{datetime.now().strftime('%Y%m%d%H%M%S')}"

        if self.version_manager:
            self.version_manager.create_version(
                resource_name=getattr(resource, "name", "unknown"),
                resource_type=str(getattr(resource, "resource_type", "unknown")),
                version=new_version,
                parent_version=parent_version,
                commit_message=commit_message,
                metadata={"evaluation_scores": str(evaluation_scores)},
            )

        trace = EvolutionTrace(
            operator=EvolutionOperator.COMMIT,
            resource_name=getattr(resource, "name", "unknown"),
            resource_type=str(getattr(resource, "resource_type", "unknown")),
            input_state=parent_version,
            output_state=new_version,
        )
        self.traces.append(trace)
        return new_version

    def validate(self, resource: Any, parent_version: str, **kwargs) -> bool:
        """验证父版本号是否有效"""
        return parent_version is not None


class RollbackOperator(EvolutionOperatorBase):
    """Rollback: 回滚到历史版本

    职责:
    - 接收资源名称和目标版本号
    - 通过资源集合执行回滚
    - 记录操作追踪
    """

    def __init__(self, resource_collection: Optional[Any] = None) -> None:
        """初始化 Rollback 操作符

        参数:
            resource_collection: 资源集合实例（可选）
        """
        self.resource_collection = resource_collection
        self.traces: List[EvolutionTrace] = []

    def execute(self, resource_name: str, target_version: str, **kwargs) -> bool:
        """回滚到指定版本

        参数:
            resource_name: 资源名称
            target_version: 目标版本号

        返回:
            bool: 是否回滚成功
        """
        if self.resource_collection:
            success = self.resource_collection.rollback(resource_name, target_version)
        else:
            success = False

        trace = EvolutionTrace(
            operator=EvolutionOperator.ROLLBACK,
            resource_name=resource_name,
            resource_type="unknown",
            input_state=target_version,
            output_state="rolled_back" if success else "failed",
        )
        self.traces.append(trace)
        return success

    def validate(self, resource_name: str, target_version: str, **kwargs) -> bool:
        """验证回滚参数是否有效"""
        return resource_name is not None and target_version is not None
