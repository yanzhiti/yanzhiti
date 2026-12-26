# -*- coding: utf-8 -*-
"""Smart Model Router - Intelligent local/cloud model switching.

This module provides intelligent routing between local models (Ollama/LMStudio)
and cloud models based on task complexity, context, and performance requirements.

Features:
1. Task Complexity Analysis - Automatically detect if a task needs a large model
2. Smart Routing - Route simple tasks to local models, complex tasks to cloud
3. Fallback Mechanism - Auto-fallback to cloud if local model fails
4. Performance Optimization - Keep local model warm for faster response
5. Cost Optimization - Minimize cloud API calls for simple tasks

Usage:
    router = SmartModelRouter()
    decision = router.decide_route("帮我创建一个网站")
    # Returns: {"route": "cloud", "reason": "complex_task", "confidence": 0.95}
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger(__name__)


class Route(Enum):
    """Routing decision enum."""
    LOCAL = "local"
    CLOUD = "cloud"
    PARALLEL = "parallel"  # Use both and pick best result


@dataclass
class RoutingDecision:
    """Routing decision result."""
    route: Route
    reasons: list[str] = field(default_factory=list)
    confidence: float = 0.0  # 0.0 - 1.0
    estimated_tokens: int = 0
    suggested_model: Optional[str] = None


class TaskComplexityAnalyzer:
    """Analyze task complexity to determine routing."""
    
    # Keywords indicating complex tasks (need large model)
    COMPLEX_INDICATORS = {
        # Code generation
        "代码", "code", "programming", "开发", "debug", "算法",
        "function", "class", "api", "database", "sql",
        
        # Complex reasoning
        "分析", "analyze", "推理", "reasoning", "逻辑", "logic",
        "比较", "compare", "评估", "evaluate", "优化", "optimize",
        
        # Creative tasks
        "创作", "create", "设计", "design", "写作", "write",
        "故事", "story", "文章", "article", "文案", "copywriting",
        
        # Multi-step tasks
        "项目", "project", "系统", "system", "应用", "application",
        "网站", "website", "自动化", "automation", "workflow",
        
        # Data processing
        "数据", "data", "报告", "report", "可视化", "visualization",
        "统计", "statistics", "图表", "chart", "excel", "csv",
        
        # Technical tasks
        "配置", "configure", "部署", "deploy", "架构", "architecture",
        "性能", "performance", "安全", "security", "测试", "test",
    }
    
    # Keywords indicating simple tasks (can use local model)
    SIMPLE_INDICATORS = {
        "你好", "hello", "hi", "hey",
        "谢谢", "thanks", "thank you",
        "再见", "bye", "goodbye",
        "是", "否", "yes", "no",
        "什么", "what", "谁", "who", "哪里", "where",
        "时间", "time", "日期", "date",
        "简单", "simple", "快速", "quick",
    }
    
    # Task type complexity scores (0-10)
    TASK_TYPE_SCORES = {
        "greeting": 1,      # 问候
        "question": 2,      # 简单问题
        "translation": 3,   # 翻译
        "summarization": 4, # 摘要
        "explanation": 5,   # 解释
        "code_snippet": 6,  # 代码片段
        "analysis": 7,      # 分析
        "creation": 8,      # 创作
        "system_design": 9, # 系统设计
        "complex_project": 10,  # 复杂项目
    }
    
    def analyze(self, text: str) -> dict[str, Any]:
        """Analyze task complexity.
        
        Args:
            text: User input text
            
        Returns:
            Analysis result with complexity score and indicators
        """
        text_lower = text.lower()
        words = text.split()
        
        # Count complex indicators
        complex_count = sum(
            1 for indicator in self.COMPLEX_INDICATORS
            if indicator in text_lower
        )
        
        # Count simple indicators
        simple_count = sum(
            1 for indicator in self.SIMPLE_INDICATORS
            if indicator in text_lower
        )
        
        # Calculate base complexity score (0-10)
        complexity_score = min(10, complex_count * 2)
        
        # Adjust based on text length
        word_count = len(words)
        if word_count < 5:
            complexity_score = max(1, complexity_score - 2)
        elif word_count > 50:
            complexity_score = min(10, complexity_score + 1)
        
        # Detect task type
        task_type = self._detect_task_type(text_lower)
        type_score = self.TASK_TYPE_SCORES.get(task_type, 5)
        
        # Final score is weighted average
        final_score = (complexity_score + type_score) / 2
        
        return {
            "complexity_score": final_score,
            "task_type": task_type,
            "complex_indicators": complex_count,
            "simple_indicators": simple_count,
            "word_count": word_count,
            "is_complex": final_score >= 6,
        }
    
    def _detect_task_type(self, text: str) -> str:
        """Detect task type from text."""
        if any(w in text for w in ["你好", "hello", "hi"]):
            return "greeting"
        elif any(w in text for w in ["翻译", "translate", "translation"]):
            return "translation"
        elif any(w in text for w in ["总结", "summarize", "摘要"]):
            return "summarization"
        elif any(w in text for w in ["解释", "explain", "什么是"]):
            return "explanation"
        elif any(w in text for w in ["代码", "code", "函数"]):
            return "code_snippet"
        elif any(w in text for w in ["分析", "analyze", "数据"]):
            return "analysis"
        elif any(w in text for w in ["创建", "create", "设计", "design"]):
            return "creation"
        elif any(w in text for w in ["系统", "system", "架构", "architecture"]):
            return "system_design"
        elif any(w in text for w in ["项目", "project", "应用", "app"]):
            return "complex_project"
        else:
            return "question"


class SmartModelRouter:
    """Smart model router for local/cloud model selection.
    
    This router intelligently decides whether to use local models (Ollama/LMStudio)
    or cloud models based on task complexity, context, and performance requirements.
    """
    
    def __init__(
        self,
        local_model_name: str = "ollama/llama3.2",
        cloud_model_name: str = "openai/gpt-4o-mini",
        complexity_threshold: float = 6.0,
        enable_parallel: bool = False,
    ):
        """Initialize the smart router.
        
        Args:
            local_model_name: Name of the local model to use
            cloud_model_name: Name of the cloud model to use
            complexity_threshold: Threshold (0-10) above which to use cloud model
            enable_parallel: Whether to enable parallel execution mode
        """
        self.analyzer = TaskComplexityAnalyzer()
        self.local_model_name = local_model_name
        self.cloud_model_name = cloud_model_name
        self.complexity_threshold = complexity_threshold
        self.enable_parallel = enable_parallel
        
        # Statistics
        self.stats = {
            "total_requests": 0,
            "local_routes": 0,
            "cloud_routes": 0,
            "parallel_routes": 0,
            "avg_local_time": 0.0,
            "avg_cloud_time": 0.0,
        }
    
    def decide_route(
        self,
        text: str,
        context: Optional[dict[str, Any]] = None,
    ) -> RoutingDecision:
        """Decide which route to take.
        
        Args:
            text: User input text
            context: Optional context information
            
        Returns:
            Routing decision
        """
        self.stats["total_requests"] += 1
        context = context or {}
        
        # Analyze task complexity
        analysis = self.analyzer.analyze(text)
        complexity_score = analysis["complexity_score"]
        
        reasons = []
        
        # Decision logic
        if analysis["task_type"] == "greeting":
            route = Route.LOCAL
            reasons.append("simple_greeting")
            confidence = 0.95
            
        elif complexity_score < 4:
            route = Route.LOCAL
            reasons.append(f"low_complexity:{complexity_score:.1f}")
            confidence = 0.9
            
        elif complexity_score < self.complexity_threshold:
            # Medium complexity - could use either
            # Prefer local for cost/performance
            route = Route.LOCAL
            reasons.append(f"medium_complexity:{complexity_score:.1f}")
            reasons.append("prefer_local_for_cost")
            confidence = 0.75
            
        elif complexity_score >= 8:
            # High complexity - definitely use cloud
            route = Route.CLOUD
            reasons.append(f"high_complexity:{complexity_score:.1f}")
            reasons.append("requires_advanced_capabilities")
            confidence = 0.95
            
        else:
            # Above threshold but not extremely complex
            if self.enable_parallel:
                route = Route.PARALLEL
                reasons.append(f"medium_high_complexity:{complexity_score:.1f}")
                reasons.append("parallel_for_quality")
                confidence = 0.8
            else:
                route = Route.CLOUD
                reasons.append(f"above_threshold:{complexity_score:.1f}")
                confidence = 0.85
        
        # Update stats
        if route == Route.LOCAL:
            self.stats["local_routes"] += 1
        elif route == Route.CLOUD:
            self.stats["cloud_routes"] += 1
        else:
            self.stats["parallel_routes"] += 1
        
        suggested_model = (
            self.cloud_model_name if route == Route.CLOUD
            else self.local_model_name
        )
        
        return RoutingDecision(
            route=route,
            reasons=reasons,
            confidence=confidence,
            estimated_tokens=self._estimate_tokens(text),
            suggested_model=suggested_model,
        )
    
    def _estimate_tokens(self, text: str) -> int:
        """Estimate token count for text.
        
        Rough estimation: 1 token ≈ 4 characters for English,
        1 token ≈ 1.5 characters for Chinese.
        """
        # Simple heuristic
        char_count = len(text)
        # Assume mixed content
        estimated_tokens = int(char_count / 2.5)
        return max(1, estimated_tokens)
    
    def get_stats(self) -> dict[str, Any]:
        """Get routing statistics."""
        total = self.stats["total_requests"]
        if total == 0:
            return self.stats
        
        return {
            **self.stats,
            "local_percentage": (self.stats["local_routes"] / total) * 100,
            "cloud_percentage": (self.stats["cloud_routes"] / total) * 100,
            "parallel_percentage": (self.stats["parallel_routes"] / total) * 100,
        }
    
    def should_fallback_to_cloud(
        self,
        local_result: Optional[Any],
        error: Optional[Exception] = None,
    ) -> bool:
        """Determine if we should fallback to cloud model.
        
        Args:
            local_result: Result from local model
            error: Error if local model failed
            
        Returns:
            Whether to fallback to cloud
        """
        if error is not None:
            logger.warning(f"Local model failed, fallback to cloud: {error}")
            return True
        
        if local_result is None:
            return True
        
        # Check if result quality is poor (heuristic)
        if isinstance(local_result, str):
            if len(local_result) < 10:  # Too short
                logger.info("Local model result too short, considering fallback")
                return True
            if "error" in local_result.lower() or "fail" in local_result.lower():
                logger.info("Local model returned error indication")
                return True
        
        return False


# Global router instance
_router_instance: Optional[SmartModelRouter] = None


def get_smart_router() -> SmartModelRouter:
    """Get global smart router instance."""
    global _router_instance
    if _router_instance is None:
        _router_instance = SmartModelRouter()
    return _router_instance
