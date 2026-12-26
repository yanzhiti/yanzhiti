"""Reflection 优化器 - 基于反思的改进模式

从 Autogenesis ReflectionOptimizer 移植，适配 EvoAgent SDK。

核心模式: Reflect-then-Improve
1. Reflect: 分析失败上下文，生成改进假设
2. Improve: 基于假设生成改进版本

设计原则:
1. 使用 LLM 生成反思分析和改进方案
2. 支持 RSPL ResourceEntity 对象
3. 支持历史反思聚合（批量反思）
4. 可配置最大迭代次数和改进策略
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .base import BaseOptimizer, OptimizationResult

logger = logging.getLogger(__name__)


# ============================================================
# 提示词模板
# ============================================================

REFLECTION_SYSTEM_PROMPT = """你是一位专业的 AI 系统优化专家。你的任务是分析 Agent 执行失败的原因，
并生成具体的改进建议。

请按照以下格式输出你的分析：
1. **根本原因分析**: 识别导致失败的核心问题
2. **改进假设**: 针对每个识别出的问题，提出具体的改进方案
3. **优先级排序**: 按影响程度对改进方案排序
4. **预期效果**: 评估每个改进方案的预期效果"""

REFLECTION_USER_TEMPLATE = """## 任务描述
{task}

## 当前资源内容
{resource_content}

## 执行结果
{execution_result}

## 失败原因
{failure_reason}

{historical_context}

请分析以上失败原因，并生成改进假设。"""

IMPROVEMENT_SYSTEM_PROMPT = """你是一位专业的 AI 系统优化专家。你的任务是根据反思分析结果，
生成改进后的资源内容。

要求:
1. 保持资源的核心功能不变
2. 只修改与失败相关的部分
3. 确保改进后的内容清晰、可执行
4. 输出完整的改进后内容，不要省略任何部分"""

IMPROVEMENT_USER_TEMPLATE = """## 任务描述
{task}

## 当前资源内容
{resource_content}

## 反思分析
{reflection_analysis}

{memory_context}

请根据反思分析，生成改进后的完整资源内容。"""


# ============================================================
# 反思假设数据类
# ============================================================

@dataclass
class ReflectionHypothesis:
    """反思改进假设

    属性:
        hypothesis: 改进假设描述
        confidence: 置信度 (0.0 ~ 1.0)
        target_aspect: 改进目标方面
        reasoning: 推理过程
    """
    hypothesis: str
    confidence: float = 0.5
    target_aspect: str = ""
    reasoning: str = ""


# ============================================================
# Reflection 优化器
# ============================================================

class ReflectionOptimizer(BaseOptimizer):
    """基于反思的优化器

    实现 Reflect-then-Improve 模式:
    1. reflect(): 分析失败上下文，生成改进假设列表
    2. improve(): 基于假设列表，生成改进后的资源
    3. optimize(): 完整的反思优化流程

    参数:
        llm_client: LLM 客户端（来自 ModelManager 的 LLMClient 实例）
        model_name: 使用的模型名称
        max_iterations: 最大优化迭代次数
        batch_size: 历史反思聚合批量大小
    """

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        model_name: str = "gpt-4o",
        max_iterations: int = 3,
        batch_size: int = 5,
    ):
        self.llm_client = llm_client
        self.model_name = model_name
        self.max_iterations = max_iterations
        self.batch_size = batch_size
        # 历史反思记录
        self._historical_reflections: List[str] = []

    def name(self) -> str:
        """返回优化器名称"""
        return "reflection"

    def validate_input(self, resource: Any, feedback: Dict[str, Any]) -> bool:
        """验证输入是否有效

        要求:
        - resource 非空
        - feedback 非空
        - feedback 包含 error 或 failure_reason 或 task 字段
        """
        if resource is None or feedback is None:
            return False
        # 至少需要一种失败信息或任务描述
        has_failure_info = (
            "error" in feedback
            or "failure_reason" in feedback
            or "task" in feedback
        )
        return has_failure_info

    def _extract_resource_content(self, resource: Any) -> str:
        """从资源中提取文本内容

        支持 RSPL ResourceEntity 和纯文本。

        参数:
            resource: 资源对象

        返回:
            str: 资源的文本内容
        """
        # RSPL ResourceEntity
        if hasattr(resource, "state"):
            state = resource.state
            if isinstance(state, dict):
                # 尝试提取常见的内容字段
                for key in ["template", "content", "code", "text", "prompt"]:
                    if key in state:
                        return str(state[key])
                # 回退: 序列化整个 state
                return str(state)
            return str(state)
        # 纯文本
        return str(resource)

    def _apply_improvement(self, resource: Any, improved_content: str) -> Any:
        """将改进内容应用到资源

        对于 RSPL ResourceEntity，更新 state；
        对于纯文本，直接返回改进后的内容。

        参数:
            resource: 原始资源
            improved_content: 改进后的内容

        返回:
            更新后的资源
        """
        if hasattr(resource, "state"):
            # RSPL ResourceEntity - 创建新的 state
            new_state = dict(resource.state) if isinstance(resource.state, dict) else {}
            # 尝试更新对应的内容字段
            updated = False
            for key in ["template", "content", "code", "text", "prompt"]:
                if key in new_state:
                    new_state[key] = improved_content
                    updated = True
                    break
            if not updated:
                new_state["content"] = improved_content
            # 返回更新后的资源（保持原类型）
            resource.state = new_state
            return resource
        # 纯文本 - 直接返回改进后的内容
        return improved_content

    async def reflect(
        self,
        failure_context: Dict[str, Any],
        resource: Optional[Any] = None,
    ) -> List[ReflectionHypothesis]:
        """分析失败上下文，生成改进假设

        参数:
            failure_context: 失败上下文，包含:
                - task: 任务描述
                - execution_result: 执行结果
                - failure_reason: 失败原因
                - error: 错误信息
            resource: 待优化的资源（可选）

        返回:
            List[ReflectionHypothesis]: 改进假设列表
        """
        task = failure_context.get("task", "未知任务")
        execution_result = failure_context.get("execution_result", "")
        failure_reason = failure_context.get("failure_reason", failure_context.get("error", "未知原因"))

        # 构建资源内容
        resource_content = self._extract_resource_content(resource) if resource else "无资源内容"

        # 构建历史反思上下文
        historical_context = ""
        if self._historical_reflections:
            recent = self._historical_reflections[-self.batch_size:]
            historical_context = "## 历史反思记录\n"
            for i, ref in enumerate(recent):
                historical_context += f"### 反思 {i + 1}\n{ref}\n\n"

        # 如果没有 LLM 客户端，返回基于规则的分析
        if self.llm_client is None:
            return self._rule_based_reflect(failure_context, resource_content)

        # 使用 LLM 生成反思
        from ..model_manager import ChatMessage

        user_prompt = REFLECTION_USER_TEMPLATE.format(
            task=task,
            resource_content=resource_content,
            execution_result=execution_result,
            failure_reason=failure_reason,
            historical_context=historical_context,
        )

        messages = [
            ChatMessage(role="system", content=REFLECTION_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_prompt),
        ]

        try:
            result = await self.llm_client.chat_completion(
                messages=messages,
                model=self.model_name,
                temperature=0.3,
            )
            reflection_text = result.content
            # 记录到历史
            self._historical_reflections.append(reflection_text)
            # 解析假设
            return self._parse_hypotheses(reflection_text)
        except Exception as e:
            logger.warning(f"LLM 反思生成失败: {e}, 回退到规则分析")
            return self._rule_based_reflect(failure_context, resource_content)

    def _rule_based_reflect(
        self,
        failure_context: Dict[str, Any],
        resource_content: str,
    ) -> List[ReflectionHypothesis]:
        """基于规则的反思分析（LLM 不可用时的回退方案）

        参数:
            failure_context: 失败上下文
            resource_content: 资源内容

        返回:
            List[ReflectionHypothesis]: 基于规则的改进假设
        """
        hypotheses = []
        failure_reason = failure_context.get("failure_reason", failure_context.get("error", ""))

        # 常见失败模式分析
        if "timeout" in str(failure_reason).lower():
            hypotheses.append(ReflectionHypothesis(
                hypothesis="减少步骤数量或简化任务分解",
                confidence=0.7,
                target_aspect="效率",
                reasoning="超时通常意味着任务过于复杂或步骤过多",
            ))

        if "format" in str(failure_reason).lower() or "parse" in str(failure_reason).lower():
            hypotheses.append(ReflectionHypothesis(
                hypothesis="明确输出格式要求，添加格式示例",
                confidence=0.8,
                target_aspect="格式规范",
                reasoning="格式错误通常因为指令不够明确",
            ))

        if "error" in str(failure_reason).lower():
            hypotheses.append(ReflectionHypothesis(
                hypothesis="添加错误处理和边界条件说明",
                confidence=0.6,
                target_aspect="健壮性",
                reasoning="执行错误可能源于缺少异常处理指导",
            ))

        # 通用改进假设
        if not hypotheses:
            hypotheses.append(ReflectionHypothesis(
                hypothesis="优化指令的清晰度和具体性",
                confidence=0.5,
                target_aspect="清晰度",
                reasoning="通用改进: 使指令更明确、更具体",
            ))

        return hypotheses

    def _parse_hypotheses(self, reflection_text: str) -> List[ReflectionHypothesis]:
        """从反思文本中解析改进假设

        参数:
            reflection_text: LLM 生成的反思文本

        返回:
            List[ReflectionHypothesis]: 解析出的改进假设列表
        """
        hypotheses = []
        lines = reflection_text.strip().split("\n")
        current_hypothesis = None

        for line in lines:
            line = line.strip()
            if not line:
                continue

            # 检测假设标题行（如 "1. **改进假设**: ..." 或 "- 改进假设: ..."）
            if any(marker in line for marker in ["改进假设", "hypothesis", "建议"]):
                # 提取假设内容
                content = line
                for marker in ["改进假设", "hypothesis", "建议"]:
                    if marker in line:
                        parts = line.split(marker, 1)
                        if len(parts) > 1:
                            content = parts[1].strip().lstrip(":：* ")
                            break

                current_hypothesis = ReflectionHypothesis(
                    hypothesis=content,
                    confidence=0.5,
                    target_aspect="",
                    reasoning="",
                )
                hypotheses.append(current_hypothesis)

            elif current_hypothesis and any(kw in line.lower() for kw in ["confidence", "置信度"]):
                # 尝试提取置信度
                try:
                    import re
                    nums = re.findall(r"[\d.]+", line)
                    if nums:
                        current_hypothesis.confidence = min(float(nums[0]), 1.0)
                except (ValueError, IndexError):
                    pass

        # 如果没有解析到结构化假设，将整个文本作为一个假设
        if not hypotheses:
            hypotheses.append(ReflectionHypothesis(
                hypothesis=reflection_text[:500],
                confidence=0.5,
                target_aspect="综合",
                reasoning="LLM 生成的综合反思分析",
            ))

        return hypotheses

    async def improve(
        self,
        resource: Any,
        hypotheses: List[ReflectionHypothesis],
        task: str = "",
    ) -> Any:
        """基于改进假设，生成改进后的资源

        参数:
            resource: 待改进的资源
            hypotheses: 改进假设列表
            task: 任务描述

        返回:
            改进后的资源
        """
        resource_content = self._extract_resource_content(resource)

        # 构建假设摘要
        hypotheses_summary = "\n".join([
            f"- [{h.confidence:.0%}] {h.hypothesis} (目标: {h.target_aspect})"
            for h in hypotheses
        ])

        # 如果没有 LLM 客户端，返回基于规则的改进
        if self.llm_client is None:
            return self._rule_based_improve(resource, hypotheses)

        # 使用 LLM 生成改进
        from ..model_manager import ChatMessage

        user_prompt = IMPROVEMENT_USER_TEMPLATE.format(
            task=task,
            resource_content=resource_content,
            reflection_analysis=hypotheses_summary,
            memory_context="",
        )

        messages = [
            ChatMessage(role="system", content=IMPROVEMENT_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_prompt),
        ]

        try:
            result = await self.llm_client.chat_completion(
                messages=messages,
                model=self.model_name,
                temperature=0.3,
            )
            improved_content = result.content
            return self._apply_improvement(resource, improved_content)
        except Exception as e:
            logger.warning(f"LLM 改进生成失败: {e}, 回退到规则改进")
            return self._rule_based_improve(resource, hypotheses)

    def _rule_based_improve(self, resource: Any, hypotheses: List[ReflectionHypothesis]) -> Any:
        """基于规则的改进（LLM 不可用时的回退方案）

        参数:
            resource: 原始资源
            hypotheses: 改进假设列表

        返回:
            改进后的资源
        """
        content = self._extract_resource_content(resource)
        # 简单规则: 在内容末尾追加改进建议
        improvements = "\n\n# 改进建议\n"
        for h in hypotheses:
            improvements += f"- {h.hypothesis}\n"

        improved = content + improvements
        return self._apply_improvement(resource, improved)

    async def optimize(self, resource: Any, feedback: Dict[str, Any], **kwargs) -> OptimizationResult:
        """执行完整的反思优化流程

        流程:
        1. 验证输入
        2. 反思分析 -> 生成改进假设
        3. 应用改进 -> 生成优化版本
        4. 返回优化结果

        参数:
            resource: 待优化的资源
            feedback: 反馈信息字典，包含:
                - task: 任务描述
                - execution_result: 执行结果
                - failure_reason: 失败原因
                - error: 错误信息
            **kwargs: 额外参数
                - max_iterations: 覆盖默认最大迭代次数

        返回:
            OptimizationResult: 优化结果
        """
        # 验证输入
        if not self.validate_input(resource, feedback):
            return OptimizationResult(
                success=False,
                original_content=resource,
                optimized_content=resource,
                improvement_score=0.0,
                feedback="输入验证失败: resource 或 feedback 无效",
            )

        original_content = self._extract_resource_content(resource)
        max_iter = kwargs.get("max_iterations", self.max_iterations)
        task = feedback.get("task", "")

        current_resource = resource
        best_score = 0.0
        best_resource = resource
        all_feedback = []

        for iteration in range(max_iter):
            # 构建失败上下文
            failure_context = {
                "task": task,
                "execution_result": feedback.get("execution_result", ""),
                "failure_reason": feedback.get("failure_reason", feedback.get("error", "")),
            }

            # 步骤 1: 反思
            hypotheses = await self.reflect(failure_context, current_resource)

            if not hypotheses:
                all_feedback.append(f"迭代 {iteration + 1}: 未生成改进假设")
                continue

            # 步骤 2: 改进
            improved_resource = await self.improve(current_resource, hypotheses, task)

            # 评估改进（基于假设置信度的简单评估）
            avg_confidence = sum(h.confidence for h in hypotheses) / len(hypotheses) if hypotheses else 0.0
            all_feedback.append(
                f"迭代 {iteration + 1}: 生成 {len(hypotheses)} 个假设, "
                f"平均置信度 {avg_confidence:.2f}"
            )

            if avg_confidence > best_score:
                best_score = avg_confidence
                best_resource = improved_resource

            current_resource = improved_resource

        # 构建结果
        optimized_content = self._extract_resource_content(best_resource)
        success = best_score > 0.0 and optimized_content != original_content

        return OptimizationResult(
            success=success,
            original_content=original_content,
            optimized_content=optimized_content,
            improvement_score=best_score,
            feedback="\n".join(all_feedback),
            iterations=max_iter,
            metadata={
                "optimizer": "reflection",
                "hypotheses_count": len(self._historical_reflections),
            },
        )

    def add_historical_reflection(self, reflection_text: str) -> None:
        """添加历史反思记录

        参数:
            reflection_text: 反思文本
        """
        self._historical_reflections.append(reflection_text)

    def clear_history(self) -> None:
        """清除历史反思记录"""
        self._historical_reflections.clear()

    @property
    def historical_reflections(self) -> List[str]:
        """获取历史反思记录"""
        return list(self._historical_reflections)
