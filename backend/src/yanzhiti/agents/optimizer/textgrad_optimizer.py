"""TextGrad 优化器 - 基于文本梯度的优化模式

从 Autogenesis TextGradOptimizer 和 TextGrad 库移植，适配 EvoAgent SDK。

核心思想 (Yuksekgonul et al., 2025):
将自然语言反馈视为"梯度信号"，通过 LLM 计算"文本梯度"，
再将梯度应用到资源上生成改进版本。

模式:
1. compute_text_gradient(): 从反馈中计算"文本梯度"
2. apply_gradient(): 将梯度应用到资源上
3. optimize(): 完整的 TextGrad 优化流程

设计原则:
1. 反馈即梯度: 自然语言反馈 = 优化方向
2. 约束感知: 支持自然语言约束条件
3. 梯度记忆: 可配置历史梯度记忆窗口
4. 兼容 RSPL: 支持 ResourceEntity 对象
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

GRADIENT_SYSTEM_PROMPT = """你是一位专业的 AI 系统优化专家。你的任务是分析反馈信息，
并生成具体的"文本梯度"——即针对当前资源的改进方向和具体建议。

文本梯度类似于深度学习中的梯度，但以自然语言形式表达:
- 指出当前资源中需要改进的具体位置
- 说明改进的方向（应该增加、删除、修改什么）
- 给出改进的具体建议

请确保你的梯度建议:
1. 具体且可操作
2. 直接针对反馈中提到的问题
3. 保持资源的核心功能不变"""

GRADIENT_USER_TEMPLATE = """## 当前资源
{resource_content}

## 资源描述
{resource_description}

## 反馈信息
{feedback_text}

## 约束条件
{constraints}

请分析以上反馈，生成文本梯度（改进方向和建议）。"""

APPLY_GRADIENT_SYSTEM_PROMPT = """你是一位专业的 AI 系统优化专家。你的任务是根据文本梯度（改进方向），
生成改进后的资源内容。

要求:
1. 严格按照梯度指示进行修改
2. 只修改梯度指出的部分，保持其他部分不变
3. 确保改进后的内容完整、可执行
4. 输出格式: 在 <IMPROVED_VARIABLE> 和 </IMPROVED_VARIABLE> 标签之间输出改进后的完整内容"""

APPLY_GRADIENT_USER_TEMPLATE = """## 当前资源
{resource_content}

## 文本梯度（改进方向）
{gradient}

## 约束条件
{constraints}

{gradient_memory_text}

请根据文本梯度，生成改进后的完整资源内容。
必须在 <IMPROVED_VARIABLE> 和 </IMPROVED_VARIABLE> 标签之间输出。"""

DEFAULT_CONSTRAINTS = [
    "保持资源的核心功能不变",
    "确保改进后的内容清晰、可执行",
    "不要改变资源的基本结构",
    "改进应该是渐进式的，不要做大幅重构",
]


# ============================================================
# 文本梯度数据类
# ============================================================

@dataclass
class TextGradient:
    """文本梯度 - 自然语言形式的改进方向

    属性:
        gradient_text: 梯度文本（改进方向和建议）
        source_feedback: 来源反馈
        confidence: 置信度 (0.0 ~ 1.0)
        target_aspect: 改进目标方面
    """
    gradient_text: str
    source_feedback: str = ""
    confidence: float = 0.5
    target_aspect: str = ""


# ============================================================
# TextGrad 优化器
# ============================================================

class TextGradOptimizer(BaseOptimizer):
    """基于文本梯度的优化器

    实现 TextGrad 模式 (Yuksekgonul et al., 2025):
    1. compute_text_gradient(): 从反馈中计算"文本梯度"
    2. apply_gradient(): 将梯度应用到资源上
    3. optimize(): 完整的 TextGrad 优化流程

    参数:
        llm_client: LLM 客户端（来自 ModelManager 的 LLMClient 实例）
        model_name: 使用的模型名称
        constraints: 自然语言约束条件列表
        gradient_memory: 梯度记忆窗口大小（0 表示不使用）
        max_iterations: 最大优化迭代次数
        improvement_tags: 改进内容的标记标签
    """

    def __init__(
        self,
        llm_client: Optional[Any] = None,
        model_name: str = "gpt-4o",
        constraints: Optional[List[str]] = None,
        gradient_memory: int = 0,
        max_iterations: int = 3,
        improvement_tags: Optional[List[str]] = None,
    ):
        self.llm_client = llm_client
        self.model_name = model_name
        self.constraints = constraints or list(DEFAULT_CONSTRAINTS)
        self.gradient_memory = gradient_memory
        self.max_iterations = max_iterations
        self.improvement_tags = improvement_tags or ["<IMPROVED_VARIABLE>", "</IMPROVED_VARIABLE>"]
        # 梯度记忆存储
        self._gradient_memory_dict: Dict[str, List[Dict[str, str]]] = {}

    def name(self) -> str:
        """返回优化器名称"""
        return "textgrad"

    def validate_input(self, resource: Any, feedback: Dict[str, Any]) -> bool:
        """验证输入是否有效

        要求:
        - resource 非空
        - feedback 非空
        - feedback 包含 feedback_text 或 scores 或 error 字段
        """
        if resource is None or feedback is None:
            return False
        has_feedback = (
            "feedback_text" in feedback
            or "scores" in feedback
            or "error" in feedback
            or "failure_reason" in feedback
        )
        return has_feedback

    def _extract_resource_content(self, resource: Any) -> str:
        """从资源中提取文本内容

        参数:
            resource: 资源对象

        返回:
            str: 资源的文本内容
        """
        if hasattr(resource, "state"):
            state = resource.state
            if isinstance(state, dict):
                for key in ["template", "content", "code", "text", "prompt"]:
                    if key in state:
                        return str(state[key])
                return str(state)
            return str(state)
        return str(resource)

    def _extract_resource_description(self, resource: Any) -> str:
        """提取资源描述

        参数:
            resource: 资源对象

        返回:
            str: 资源描述
        """
        if hasattr(resource, "name"):
            desc = f"资源名称: {resource.name}"
            if hasattr(resource, "type"):
                desc += f", 类型: {resource.type}"
            if hasattr(resource, "metadata") and isinstance(resource.metadata, dict):
                if "description" in resource.metadata:
                    desc += f", 描述: {resource.metadata['description']}"
            return desc
        return "待优化的文本资源"

    def _apply_improvement(self, resource: Any, improved_content: str) -> Any:
        """将改进内容应用到资源

        参数:
            resource: 原始资源
            improved_content: 改进后的内容

        返回:
            更新后的资源
        """
        if hasattr(resource, "state"):
            new_state = dict(resource.state) if isinstance(resource.state, dict) else {}
            updated = False
            for key in ["template", "content", "code", "text", "prompt"]:
                if key in new_state:
                    new_state[key] = improved_content
                    updated = True
                    break
            if not updated:
                new_state["content"] = improved_content
            resource.state = new_state
            return resource
        return improved_content

    def _format_feedback_text(self, feedback: Dict[str, Any]) -> str:
        """将反馈字典格式化为文本

        参数:
            feedback: 反馈信息字典

        返回:
            str: 格式化后的反馈文本
        """
        parts = []
        if "feedback_text" in feedback:
            parts.append(f"反馈: {feedback['feedback_text']}")
        if "error" in feedback:
            parts.append(f"错误: {feedback['error']}")
        if "failure_reason" in feedback:
            parts.append(f"失败原因: {feedback['failure_reason']}")
        if "scores" in feedback:
            scores = feedback["scores"]
            if isinstance(scores, dict):
                score_str = ", ".join(f"{k}: {v}" for k, v in scores.items())
                parts.append(f"评分: {score_str}")
            else:
                parts.append(f"评分: {scores}")
        if "execution_result" in feedback:
            parts.append(f"执行结果: {str(feedback['execution_result'])[:500]}")
        return "\n".join(parts) if parts else "无具体反馈信息"

    def _format_constraints(self) -> str:
        """格式化约束条件

        返回:
            str: 格式化后的约束条件
        """
        if not self.constraints:
            return "无特殊约束"
        return "\n".join(f"- {c}" for c in self.constraints)

    def _get_gradient_memory_text(self, resource_key: str) -> str:
        """获取梯度记忆文本

        参数:
            resource_key: 资源标识键

        返回:
            str: 历史梯度记忆文本
        """
        if self.gradient_memory <= 0:
            return ""
        memory = self._gradient_memory_dict.get(resource_key, [])
        recent = memory[-self.gradient_memory:]
        if not recent:
            return ""
        parts = ["## 历史梯度记忆"]
        for i, grad_info in enumerate(recent):
            parts.append(f"<FEEDBACK-{i + 1}> {grad_info['value']}</FEEDBACK-{i + 1}>")
        return "\n".join(parts)

    def _update_gradient_memory(self, resource_key: str, gradient_text: str) -> None:
        """更新梯度记忆

        参数:
            resource_key: 资源标识键
            gradient_text: 梯度文本
        """
        if self.gradient_memory <= 0:
            return
        if resource_key not in self._gradient_memory_dict:
            self._gradient_memory_dict[resource_key] = []
        self._gradient_memory_dict[resource_key].append({"value": gradient_text})

    def _extract_improved_content(self, response_text: str) -> str:
        """从 LLM 响应中提取改进后的内容

        使用 improvement_tags 提取标签之间的内容。

        参数:
            response_text: LLM 响应文本

        返回:
            str: 提取的改进内容
        """
        start_tag, end_tag = self.improvement_tags
        try:
            start_idx = response_text.index(start_tag) + len(start_tag)
            end_idx = response_text.index(end_tag)
            return response_text[start_idx:end_idx].strip()
        except (ValueError, IndexError):
            # 如果标签提取失败，返回整个响应
            logger.warning("无法从 LLM 响应中提取改进内容标签，返回完整响应")
            return response_text.strip()

    async def compute_text_gradient(
        self,
        resource: Any,
        feedback: Dict[str, Any],
    ) -> TextGradient:
        """从反馈中计算"文本梯度"

        参数:
            resource: 当前资源
            feedback: 反馈信息字典

        返回:
            TextGradient: 文本梯度
        """
        resource_content = self._extract_resource_content(resource)
        resource_description = self._extract_resource_description(resource)
        feedback_text = self._format_feedback_text(feedback)
        constraints_text = self._format_constraints()

        # 如果没有 LLM 客户端，返回基于规则的梯度
        if self.llm_client is None:
            return self._rule_based_gradient(resource_content, feedback)

        from ..model_manager import ChatMessage

        user_prompt = GRADIENT_USER_TEMPLATE.format(
            resource_content=resource_content,
            resource_description=resource_description,
            feedback_text=feedback_text,
            constraints=constraints_text,
        )

        messages = [
            ChatMessage(role="system", content=GRADIENT_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_prompt),
        ]

        try:
            result = await self.llm_client.chat_completion(
                messages=messages,
                model=self.model_name,
                temperature=0.3,
            )
            gradient_text = result.content
            return TextGradient(
                gradient_text=gradient_text,
                source_feedback=feedback_text,
                confidence=0.7,
                target_aspect="综合",
            )
        except Exception as e:
            logger.warning(f"LLM 梯度计算失败: {e}, 回退到规则梯度")
            return self._rule_based_gradient(resource_content, feedback)

    def _rule_based_gradient(self, resource_content: str, feedback: Dict[str, Any]) -> TextGradient:
        """基于规则的梯度计算（LLM 不可用时的回退方案）

        参数:
            resource_content: 资源内容
            feedback: 反馈信息

        返回:
            TextGradient: 基于规则的文本梯度
        """
        feedback_text = self._format_feedback_text(feedback)
        gradient_parts = [f"根据反馈信息: {feedback_text}\n\n改进方向:"]

        if "error" in feedback:
            gradient_parts.append("- 修复错误: 添加错误处理和边界条件检查")
        if "failure_reason" in feedback:
            gradient_parts.append("- 针对失败原因进行针对性改进")
        if "scores" in feedback:
            scores = feedback["scores"]
            if isinstance(scores, dict):
                low_scores = {k: v for k, v in scores.items() if isinstance(v, (int, float)) and v < 0.6}
                if low_scores:
                    gradient_parts.append(f"- 重点提升低分项: {list(low_scores.keys())}")

        gradient_parts.append("- 提高指令的清晰度和具体性")

        return TextGradient(
            gradient_text="\n".join(gradient_parts),
            source_feedback=feedback_text,
            confidence=0.4,
            target_aspect="综合",
        )

    async def apply_gradient(
        self,
        resource: Any,
        gradient: TextGradient,
    ) -> Any:
        """将文本梯度应用到资源上

        参数:
            resource: 当前资源
            gradient: 文本梯度

        返回:
            改进后的资源
        """
        resource_content = self._extract_resource_content(resource)
        constraints_text = self._format_constraints()

        # 获取资源标识键（用于梯度记忆）
        resource_key = getattr(resource, "id", "default") if hasattr(resource, "id") else "default"
        gradient_memory_text = self._get_gradient_memory_text(resource_key)

        # 如果没有 LLM 客户端，返回基于规则的应用
        if self.llm_client is None:
            return self._rule_based_apply(resource, gradient)

        from ..model_manager import ChatMessage

        user_prompt = APPLY_GRADIENT_USER_TEMPLATE.format(
            resource_content=resource_content,
            gradient=gradient.gradient_text,
            constraints=constraints_text,
            gradient_memory_text=gradient_memory_text,
        )

        messages = [
            ChatMessage(role="system", content=APPLY_GRADIENT_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_prompt),
        ]

        try:
            result = await self.llm_client.chat_completion(
                messages=messages,
                model=self.model_name,
                temperature=0.3,
            )
            improved_content = self._extract_improved_content(result.content)

            # 更新梯度记忆
            self._update_gradient_memory(resource_key, gradient.gradient_text)

            return self._apply_improvement(resource, improved_content)
        except Exception as e:
            logger.warning(f"LLM 梯度应用失败: {e}, 回退到规则应用")
            return self._rule_based_apply(resource, gradient)

    def _rule_based_apply(self, resource: Any, gradient: TextGradient) -> Any:
        """基于规则的梯度应用（LLM 不可用时的回退方案）

        参数:
            resource: 原始资源
            gradient: 文本梯度

        返回:
            改进后的资源
        """
        content = self._extract_resource_content(resource)
        # 简单规则: 在内容中追加梯度信息
        improved = f"{content}\n\n<!-- TextGrad 改进建议 -->\n{gradient.gradient_text}"
        return self._apply_improvement(resource, improved)

    async def optimize(self, resource: Any, feedback: Dict[str, Any], **kwargs) -> OptimizationResult:
        """执行完整的 TextGrad 优化流程

        流程:
        1. 验证输入
        2. 计算文本梯度
        3. 应用梯度生成改进版本
        4. （可选）多轮迭代
        5. 返回优化结果

        参数:
            resource: 待优化的资源
            feedback: 反馈信息字典，包含:
                - feedback_text: 反馈文本
                - error: 错误信息
                - failure_reason: 失败原因
                - scores: 评分字典
                - execution_result: 执行结果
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

        current_resource = resource
        gradients_applied: List[TextGradient] = []
        all_feedback = []

        for iteration in range(max_iter):
            # 步骤 1: 计算文本梯度
            gradient = await self.compute_text_gradient(current_resource, feedback)
            gradients_applied.append(gradient)

            all_feedback.append(
                f"迭代 {iteration + 1}: 计算梯度 (置信度: {gradient.confidence:.2f}, "
                f"目标: {gradient.target_aspect})"
            )

            # 步骤 2: 应用梯度
            improved_resource = await self.apply_gradient(current_resource, gradient)
            current_resource = improved_resource

        # 构建结果
        optimized_content = self._extract_resource_content(current_resource)
        # 改进分数基于梯度置信度
        avg_confidence = (
            sum(g.confidence for g in gradients_applied) / len(gradients_applied)
            if gradients_applied
            else 0.0
        )
        success = avg_confidence > 0.0 and optimized_content != original_content

        return OptimizationResult(
            success=success,
            original_content=original_content,
            optimized_content=optimized_content,
            improvement_score=avg_confidence,
            feedback="\n".join(all_feedback),
            iterations=max_iter,
            metadata={
                "optimizer": "textgrad",
                "gradients_count": len(gradients_applied),
                "gradient_memory_enabled": self.gradient_memory > 0,
                "constraints_count": len(self.constraints),
            },
        )

    def clear_gradient_memory(self) -> None:
        """清除梯度记忆"""
        self._gradient_memory_dict.clear()

    @property
    def gradient_memory_size(self) -> int:
        """获取梯度记忆中的条目总数"""
        return sum(len(v) for v in self._gradient_memory_dict.values())
