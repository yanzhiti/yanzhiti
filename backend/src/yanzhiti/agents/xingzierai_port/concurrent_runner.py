#!/usr/bin/env python3
"""
ConcurrentRunner - 并发执行器

双模型并发执行，比较返回结果，择优使用。

主要功能：
1. 同时调用本地和云端模型
2. 质量评分与比较
3. 智能选择最佳结果
4. 并发超时控制
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass
class ModelResult:
    """模型执行结果"""
    model_name: str
    content: str
    success: bool
    latency_ms: float
    error: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class QualityScore:
    """质量评分"""
    overall: float  # 0.0 - 1.0
    completeness: float  # 回答完整性
    correctness: float  # 回答正确性
    clarity: float  # 表达清晰度
    details: Dict[str, Any] = field(default_factory=dict)


class QualityScorer:
    """
    质量评分器

    对模型返回的内容进行质量评估。
    """

    def __init__(self):
        self.weights = {
            "completeness": 0.3,
            "correctness": 0.4,
            "clarity": 0.3,
        }

    def score(self, content: str, prompt: str = "") -> QualityScore:
        """
        对内容进行质量评分

        Args:
            content: 模型返回的内容
            prompt: 原始 prompt（可选）

        Returns:
            QualityScore: 质量评分
        """
        # 1. 完整性评分
        completeness = self._score_completeness(content, prompt)

        # 2. 正确性评分
        correctness = self._score_correctness(content, prompt)

        # 3. 清晰度评分
        clarity = self._score_clarity(content)

        # 计算总分
        overall = (
            completeness * self.weights["completeness"] +
            correctness * self.weights["correctness"] +
            clarity * self.weights["clarity"]
        )

        return QualityScore(
            overall=overall,
            completeness=completeness,
            correctness=correctness,
            clarity=clarity,
            details={
                "length": len(content),
                "word_count": len(content.split()),
                "has_code": bool(re.search(r'```[\s\S]*?```', content)),
                "has_lists": bool(re.search(r'^\s*[-*\d]+\.', content, re.MULTILINE)),
            }
        )

    def _score_completeness(self, content: str, prompt: str) -> float:
        """
        评估内容完整性

        1. 检查是否为空
        2. 检查是否太短
        3. 检查是否回答了问题的各个方面
        """
        if not content or len(content.strip()) < 10:
            return 0.0

        # 长度评分
        length_score = min(len(content) / 500, 1.0)

        # 检查是否有明确的结构
        has_structure = bool(
            re.search(r'(第一|第二|首先|其次|最后|1\.|2\.|\-|•|\*)', content)
        )
        structure_score = 0.8 if has_structure else 0.5

        # 检查是否有结尾
        has_ending = bool(
            re.search(r'(。|！|？|完成|结束|以上|总结)', content[-20:] if len(content) > 20 else content)
        )
        ending_score = 0.8 if has_ending else 0.5

        return (length_score + structure_score + ending_score) / 3

    def _score_correctness(self, content: str, prompt: str) -> float:
        """
        评估内容正确性

        1. 检查是否有明显的错误标记
        2. 检查是否有不确定的表达
        """
        # 检查错误标记
        error_markers = [
            "不确定", "不知道", "无法", "不能", "错误",
            "not sure", "don't know", "cannot", "error", "wrong"
        ]
        has_error = any(marker in content.lower() for marker in error_markers)

        if has_error and len(content) < 100:
            return 0.3

        # 检查不确定表达
        uncertain_markers = [
            "可能", "也许", "大概", "perhaps", "maybe", "probably"
        ]
        has_uncertain = any(marker in content.lower() for marker in uncertain_markers)

        if has_uncertain:
            return 0.7

        return 0.85  # 默认分数

    def _score_clarity(self, content: str) -> float:
        """
        评估内容清晰度

        1. 检查格式
        2. 检查分段
        3. 检查长度适中
        """
        if not content:
            return 0.0

        # 检查代码块
        has_code = bool(re.search(r'```[\s\S]*?```', content))

        # 检查列表
        has_lists = bool(re.search(r'^\s*[-*\d]+\.', content, re.MULTILINE))

        # 检查分段
        paragraphs = content.split('\n\n')
        has_paragraphs = len(paragraphs) > 1

        # 长度适中
        ideal_length = 50 < len(content) < 2000
        length_score = 1.0 if ideal_length else 0.6

        score = length_score
        if has_code:
            score += 0.1
        if has_lists:
            score += 0.1
        if has_paragraphs:
            score += 0.1

        return min(score, 1.0)

    def compare(self, result1: ModelResult, result2: ModelResult) -> ModelResult:
        """
        比较两个结果，返回更好的

        Args:
            result1: 第一个结果
            result2: 第二个结果

        Returns:
            ModelResult: 更好的结果
        """
        if not result1.success and not result2.success:
            # 都失败，返回第一个
            return result1

        if not result1.success:
            return result2

        if not result2.success:
            return result1

        score1 = self.score(result1.content)
        score2 = self.score(result2.content)

        # 如果分数接近，优先选择延迟低的
        if abs(score1.overall - score2.overall) < 0.1:
            if result1.latency_ms < result2.latency_ms:
                logger.info(
                    f"分数相近({score1.overall:.2f} vs {score2.overall:.2f})，"
                    f"选择延迟更低的: {result1.model_name}"
                )
                return result1

        if score1.overall >= score2.overall:
            return result1
        else:
            return result2


class ConcurrentRunner:
    """
    并发执行器

    同时执行多个模型请求，智能选择最佳结果。
    """

    def __init__(
        self,
        local_model,
        cloud_model,
        timeout: float = 30.0,
    ):
        """
        初始化并发执行器

        Args:
            local_model: 本地模型实例
            cloud_model: 云端模型实例
            timeout: 超时时间（秒）
        """
        self.local_model = local_model
        self.cloud_model = cloud_model
        self.timeout = timeout
        self.scorer = QualityScorer()

    async def run_both(
        self,
        prompt: str,
        system: Optional[str] = None,
    ) -> Tuple[ModelResult, ModelResult]:
        """
        同时运行两个模型

        Args:
            prompt: 用户 prompt
            system: 系统提示（可选）

        Returns:
            Tuple[ModelResult, ModelResult]: (本地结果, 云端结果)
        """
        # 构建消息
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        # 并发执行
        local_task = self._call_model(
            self.local_model,
            messages,
            "local"
        )
        cloud_task = self._call_model(
            self.cloud_model,
            messages,
            "cloud"
        )

        try:
            local_result, cloud_result = await asyncio.wait_for(
                asyncio.gather(local_task, cloud_task),
                timeout=self.timeout
            )
            return local_result, cloud_result

        except asyncio.TimeoutError:
            logger.warning(f"并发执行超时 ({self.timeout}s)")
            # 返回超时错误
            return ModelResult(
                model_name="local",
                content="",
                success=False,
                latency_ms=self.timeout * 1000,
                error="Timeout"
            ), ModelResult(
                model_name="cloud",
                content="",
                success=False,
                latency_ms=self.timeout * 1000,
                error="Timeout"
            )

    async def _call_model(
        self,
        model,
        messages: List[Dict],
        model_type: str,
    ) -> ModelResult:
        """调用单个模型"""
        start_time = time.time()

        try:
            response = await model(messages)
            latency_ms = (time.time() - start_time) * 1000

            # 提取内容
            if hasattr(response, 'output') and hasattr(response.output, 'text'):
                content = response.output.text
            elif hasattr(response, 'choices') and response.choices:
                content = response.choices[0].message.content
            elif isinstance(response, dict):
                content = response.get('content', str(response))
            else:
                content = str(response)

            return ModelResult(
                model_name=model_type,
                content=content,
                success=True,
                latency_ms=latency_ms,
            )

        except Exception as e:
            latency_ms = (time.time() - start_time) * 1000
            logger.warning(f"模型 {model_type} 调用失败: {e}")
            return ModelResult(
                model_name=model_type,
                content="",
                success=False,
                latency_ms=latency_ms,
                error=str(e),
            )

    async def run_concurrent(
        self,
        prompt: str,
        system: Optional[str] = None,
    ) -> ModelResult:
        """
        并发运行并返回最佳结果

        Args:
            prompt: 用户 prompt
            system: 系统提示（可选）

        Returns:
            ModelResult: 最佳结果
        """
        local_result, cloud_result = await self.run_both(prompt, system)

        # 选择最佳
        best = self.scorer.compare(local_result, cloud_result)

        # 记录日志
        if best.model_name == "local":
            logger.info(
                f"并发结果: 本地模型胜出 "
                f"(本地 {local_result.latency_ms:.0f}ms, "
                f"云端 {cloud_result.latency_ms:.0f}ms)"
            )
        else:
            logger.info(
                f"并发结果: 云端模型胜出 "
                f"(本地 {local_result.latency_ms:.0f}ms, "
                f"云端 {cloud_result.latency_ms:.0f}ms)"
            )

        return best

    async def run_with_fallback(
        self,
        prompt: str,
        system: Optional[str] = None,
        prefer_local: bool = True,
    ) -> ModelResult:
        """
        带回退的运行

        策略：
        - 如果 prefer_local=True：先尝试本地，失败则用云端
        - 如果 prefer_local=False：先尝试云端，失败则用本地

        Args:
            prompt: 用户 prompt
            system: 系统提示（可选）
            prefer_local: 是否优先使用本地模型

        Returns:
            ModelResult: 执行结果
        """
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        if prefer_local:
            # 先尝试本地
            result = await self._call_model(self.local_model, messages, "local")
            if result.success:
                return result

            logger.warning("本地模型失败，尝试云端模型")
            return await self._call_model(self.cloud_model, messages, "cloud")
        else:
            # 先尝试云端
            result = await self._call_model(self.cloud_model, messages, "cloud")
            if result.success:
                return result

            logger.warning("云端模型失败，尝试本地模型")
            return await self._call_model(self.local_model, messages, "local")


# 全局质量评分器
_scorer = QualityScorer()


def get_quality_scorer() -> QualityScorer:
    """获取全局质量评分器"""
    return _scorer


async def run_concurrent(
    local_model,
    cloud_model,
    prompt: str,
    system: Optional[str] = None,
    timeout: float = 30.0,
) -> ModelResult:
    """
    便捷函数：并发运行两个模型

    Args:
        local_model: 本地模型实例
        cloud_model: 云端模型实例
        prompt: 用户 prompt
        system: 系统提示（可选）
        timeout: 超时时间（秒）

    Returns:
        ModelResult: 最佳结果
    """
    runner = ConcurrentRunner(local_model, cloud_model, timeout)
    return await runner.run_concurrent(prompt, system)


__all__ = [
    "ConcurrentRunner",
    "QualityScorer",
    "QualityScore",
    "ModelResult",
    "run_concurrent",
    "get_quality_scorer",
]
