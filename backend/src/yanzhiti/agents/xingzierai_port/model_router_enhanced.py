# -*- coding: utf-8 -*-
"""Enhanced Smart Model Router - Resource-Aware Optimization

Based on Chapter 16 of "Agentic Design Patterns" by Antonio Gulli.

This module implements intelligent routing between local models (Ollama/LMStudio)
and cloud models with the following features:
1. Task Complexity Analysis
2. Dynamic Model Selection
3. Cost Tracking and Budget Control
4. Fallback Mechanisms
5. Performance Monitoring
6. Resource-Aware Optimization

Usage:
    router = EnhancedModelRouter()
    result = router.route("帮我创建一个网站")
    # Automatically selects between local and cloud models
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Callable
from datetime import datetime

logger = logging.getLogger(__name__)


class ModelType(Enum):
    """Model type enumeration."""
    LOCAL = "local"      # Ollama, LMStudio
    CLOUD = "cloud"      # OpenAI, Claude, etc.
    BACKUP = "backup"    # Fallback model


class RoutingStrategy(Enum):
    """Routing strategy enumeration."""
    COST_OPTIMIZED = "cost_optimized"
    QUALITY_OPTIMIZED = "quality_optimized"
    BALANCED = "balanced"
    LATENCY_OPTIMIZED = "latency_optimized"


@dataclass
class ModelConfig:
    """Model configuration."""
    name: str
    model_type: ModelType
    cost_per_1k_tokens: float  # USD
    avg_latency_ms: int
    max_tokens: int
    capabilities: list[str] = field(default_factory=list)
    is_available: bool = True


@dataclass
class RoutingDecision:
    """Routing decision result."""
    selected_model: str
    model_type: ModelType
    strategy: RoutingStrategy
    reasons: list[str]
    confidence: float
    estimated_cost: float
    estimated_latency_ms: int
    fallback_model: Optional[str] = None


@dataclass
class UsageStats:
    """Model usage statistics."""
    model_name: str
    call_count: int = 0
    total_tokens: int = 0
    total_cost: float = 0.0
    avg_latency_ms: float = 0.0
    success_count: int = 0
    failure_count: int = 0
    last_used: Optional[str] = None


class CostTracker:
    """Track and manage API costs."""
    
    def __init__(self, daily_budget: float = 10.0):
        """Initialize cost tracker.
        
        Args:
            daily_budget: Daily budget in USD
        """
        self.daily_budget = daily_budget
        self.today_cost = 0.0
        self.usage_history: list[dict] = []
        self.last_reset = datetime.now().date()
    
    def reset_if_needed(self):
        """Reset daily cost if it's a new day."""
        today = datetime.now().date()
        if today != self.last_reset:
            self.today_cost = 0.0
            self.last_reset = today
            logger.info("Daily cost budget reset")
    
    def track_usage(
        self,
        model_name: str,
        tokens: int,
        cost: float,
        latency_ms: int,
    ):
        """Track model usage.
        
        Args:
            model_name: Name of the model
            tokens: Number of tokens used
            cost: Cost in USD
            latency_ms: Response latency in milliseconds
        """
        self.reset_if_needed()
        self.today_cost += cost
        
        entry = {
            "timestamp": datetime.now().isoformat(),
            "model": model_name,
            "tokens": tokens,
            "cost": cost,
            "latency_ms": latency_ms,
        }
        self.usage_history.append(entry)
        
        logger.info(
            f"Usage tracked: {model_name}, {tokens} tokens, ${cost:.4f}, "
            f"today_total: ${self.today_cost:.4f}"
        )
    
    def get_budget_status(self) -> dict[str, Any]:
        """Get current budget status.
        
        Returns:
            Budget status dictionary
        """
        self.reset_if_needed()
        remaining = self.daily_budget - self.today_cost
        percentage = (self.today_cost / self.daily_budget * 100) if self.daily_budget > 0 else 0
        
        return {
            "daily_budget": self.daily_budget,
            "today_cost": round(self.today_cost, 4),
            "remaining": round(remaining, 4),
            "percentage_used": round(percentage, 2),
            "is_over_budget": self.today_cost >= self.daily_budget,
        }
    
    def can_use_cloud_model(self, estimated_cost: float = 0.01) -> bool:
        """Check if we can afford to use cloud model.
        
        Args:
            estimated_cost: Estimated cost for this request
            
        Returns:
            Whether cloud model can be used
        """
        self.reset_if_needed()
        return (self.today_cost + estimated_cost) < self.daily_budget


class EnhancedModelRouter:
    """Enhanced model router with resource-aware optimization.
    
    Based on Chapter 16: Resource-Aware Optimization from
    "Agentic Design Patterns" by Antonio Gulli.
    
    Features:
    - Dynamic model selection based on task complexity
    - Cost tracking and budget management
    - Fallback mechanisms for reliability
    - Performance monitoring
    - Multiple routing strategies
    """
    
    # Predefined model configurations
    DEFAULT_MODELS = {
        # Local models (Ollama)
        "ollama/llama3.2": ModelConfig(
            name="ollama/llama3.2",
            model_type=ModelType.LOCAL,
            cost_per_1k_tokens=0.0,
            avg_latency_ms=500,
            max_tokens=4096,
            capabilities=["simple_qa", "summarization", "basic_coding"],
        ),
        "ollama/qwen2.5": ModelConfig(
            name="ollama/qwen2.5",
            model_type=ModelType.LOCAL,
            cost_per_1k_tokens=0.0,
            avg_latency_ms=600,
            max_tokens=8192,
            capabilities=["simple_qa", "summarization", "basic_coding", "chinese"],
        ),
        # Cloud models - GitCode AI Platform
        "gitcode/zai-glm-5": ModelConfig(
            name="zai-org/GLM-5",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.001,
            avg_latency_ms=400,
            max_tokens=8192,
            capabilities=["complex_reasoning", "coding", "analysis", "chinese"],
        ),
        "gitcode/zai-glm-5-alt": ModelConfig(
            name="zai/glm-5",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.001,
            avg_latency_ms=400,
            max_tokens=8192,
            capabilities=["complex_reasoning", "coding", "analysis", "chinese"],
        ),
        "gitcode/qwen3.5-397b": ModelConfig(
            name="Qwen/Qwen3.5-397B-A17B",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.002,
            avg_latency_ms=600,
            max_tokens=32768,
            capabilities=["complex_reasoning", "coding", "analysis", "long_context", "chinese"],
        ),
        # Cloud models - OpenAI
        "openai/gpt-4o-mini": ModelConfig(
            name="openai/gpt-4o-mini",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.00015,
            avg_latency_ms=300,
            max_tokens=16384,
            capabilities=["complex_reasoning", "coding", "analysis", "creative_writing"],
        ),
        "openai/gpt-4o": ModelConfig(
            name="openai/gpt-4o",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.0025,
            avg_latency_ms=800,
            max_tokens=128000,
            capabilities=["complex_reasoning", "coding", "analysis", "creative_writing", "vision"],
        ),
        "anthropic/claude-3-sonnet": ModelConfig(
            name="anthropic/claude-3-sonnet",
            model_type=ModelType.CLOUD,
            cost_per_1k_tokens=0.003,
            avg_latency_ms=700,
            max_tokens=200000,
            capabilities=["complex_reasoning", "coding", "analysis", "long_context"],
        ),
    }
    
    def __init__(
        self,
        default_local: str = "ollama/llama3.2",
        default_cloud: str = "gitcode/zai-glm-5",
        daily_budget: float = 10.0,
        strategy: RoutingStrategy = RoutingStrategy.BALANCED,
    ):
        """Initialize the enhanced router.
        
        Args:
            default_local: Default local model name
            default_cloud: Default cloud model name
            daily_budget: Daily budget in USD
            strategy: Routing strategy
        """
        self.models = self.DEFAULT_MODELS.copy()
        self.default_local = default_local
        self.default_cloud = default_cloud
        self.strategy = strategy
        
        # Components
        self.cost_tracker = CostTracker(daily_budget)
        self.usage_stats: dict[str, UsageStats] = {}
        
        # Fallback chain - User's GitCode models prioritized
        self.fallback_chain = [
            default_cloud,  # gitcode/zai-glm-5
            "gitcode/zai-glm-5-alt",  # Alternative GLM-5
            "gitcode/qwen3.5-397b",  # Qwen for complex tasks
            "ollama/llama3.2",  # Local fallback
        ]
        
        # Performance tracking
        self.latency_history: list[dict] = []
    
    def analyze_complexity(self, text: str) -> dict[str, Any]:
        """Analyze task complexity.
        
        Args:
            text: User input text
            
        Returns:
            Complexity analysis result
        """
        from .smart_model_router import TaskComplexityAnalyzer
        
        analyzer = TaskComplexityAnalyzer()
        return analyzer.analyze(text)
    
    def route(
        self,
        text: str,
        context: Optional[dict[str, Any]] = None,
    ) -> RoutingDecision:
        """Route request to appropriate model.
        
        Args:
            text: User input
            context: Optional context
            
        Returns:
            Routing decision
        """
        context = context or {}
        
        # Analyze task complexity
        complexity = self.analyze_complexity(text)
        complexity_score = complexity["complexity_score"]
        
        # Check budget
        budget_status = self.cost_tracker.get_budget_status()
        can_use_cloud = budget_status["is_over_budget"] is False
        
        # Determine strategy based on context
        strategy = self._determine_strategy(context, budget_status)
        
        # Select model based on strategy and complexity
        selected_model, reasons = self._select_model(
            complexity_score,
            strategy,
            can_use_cloud,
            context,
        )
        
        # Get model config
        model_config = self.models.get(selected_model)
        if not model_config:
            # Fallback to default if config not found
            selected_model = self.default_local
            model_config = self.models[selected_model]
            reasons.append("fallback_to_default")
        
        # Estimate cost and latency
        estimated_tokens = self._estimate_tokens(text)
        estimated_cost = (estimated_tokens / 1000) * model_config.cost_per_1k_tokens
        estimated_latency = model_config.avg_latency_ms
        
        # Determine fallback model
        fallback = self._get_fallback_model(selected_model)
        
        # Calculate confidence
        confidence = self._calculate_confidence(
            complexity_score,
            strategy,
            model_config,
        )
        
        return RoutingDecision(
            selected_model=selected_model,
            model_type=model_config.model_type,
            strategy=strategy,
            reasons=reasons,
            confidence=confidence,
            estimated_cost=estimated_cost,
            estimated_latency_ms=estimated_latency,
            fallback_model=fallback,
        )
    
    def _determine_strategy(
        self,
        context: dict[str, Any],
        budget_status: dict[str, Any],
    ) -> RoutingStrategy:
        """Determine routing strategy based on context.
        
        Args:
            context: Request context
            budget_status: Budget status
            
        Returns:
            Routing strategy
        """
        # Check if strategy is explicitly specified
        if "strategy" in context:
            try:
                return RoutingStrategy(context["strategy"])
            except ValueError:
                pass
        
        # Check budget constraints
        if budget_status["percentage_used"] > 90:
            return RoutingStrategy.COST_OPTIMIZED
        
        # Check latency requirements
        if context.get("require_fast_response", False):
            return RoutingStrategy.LATENCY_OPTIMIZED
        
        # Check quality requirements
        if context.get("require_high_quality", False):
            return RoutingStrategy.QUALITY_OPTIMIZED
        
        # Default to balanced
        return self.strategy
    
    def _select_model(
        self,
        complexity_score: float,
        strategy: RoutingStrategy,
        can_use_cloud: bool,
        context: dict[str, Any],
    ) -> tuple[str, list[str]]:
        """Select model based on criteria.
        
        Args:
            complexity_score: Task complexity score
            strategy: Routing strategy
            can_use_cloud: Whether cloud model can be used
            context: Request context
            
        Returns:
            Selected model name and reasons
        """
        reasons = []
        
        # Strategy-based selection
        if strategy == RoutingStrategy.COST_OPTIMIZED:
            # Always prefer local models
            if complexity_score < 7:
                reasons.append("cost_optimized:local_preferred")
                return self.default_local, reasons
            elif can_use_cloud:
                reasons.append("cost_optimized:cloud_for_complexity")
                return self.default_cloud, reasons
            else:
                reasons.append("cost_optimized:budget_exceeded_use_local")
                return self.default_local, reasons
        
        elif strategy == RoutingStrategy.QUALITY_OPTIMIZED:
            # Always prefer best quality (cloud)
            if can_use_cloud:
                reasons.append("quality_optimized:cloud_for_best_quality")
                return self.default_cloud, reasons
            else:
                reasons.append("quality_optimized:budget_exceeded_fallback_local")
                return self.default_local, reasons
        
        elif strategy == RoutingStrategy.LATENCY_OPTIMIZED:
            # Prefer faster models
            if complexity_score < 5:
                reasons.append("latency_optimized:local_for_speed")
                return self.default_local, reasons
            else:
                # Use fast cloud model
                reasons.append("latency_optimized:fast_cloud_model")
                return "openai/gpt-4o-mini", reasons
        
        else:  # BALANCED
            # Complexity-based selection
            if complexity_score < 4:
                reasons.append(f"balanced:low_complexity({complexity_score:.1f})")
                return self.default_local, reasons
            elif complexity_score < 7:
                if can_use_cloud:
                    reasons.append(f"balanced:medium_complexity({complexity_score:.1f})")
                    return self.default_cloud, reasons
                else:
                    reasons.append(f"balanced:budget_exceeded")
                    return self.default_local, reasons
            else:
                if can_use_cloud:
                    reasons.append(f"balanced:high_complexity({complexity_score:.1f})")
                    return "openai/gpt-4o", reasons
                else:
                    reasons.append(f"balanced:budget_exceeded_fallback")
                    return self.default_local, reasons
    
    def _get_fallback_model(self, primary_model: str) -> Optional[str]:
        """Get fallback model for primary model.
        
        Args:
            primary_model: Primary model name
            
        Returns:
            Fallback model name or None
        """
        # Find next available model in fallback chain
        try:
            idx = self.fallback_chain.index(primary_model)
            if idx + 1 < len(self.fallback_chain):
                return self.fallback_chain[idx + 1]
        except ValueError:
            pass
        
        # Default fallback
        return self.default_local if primary_model != self.default_local else None
    
    def _estimate_tokens(self, text: str) -> int:
        """Estimate token count.
        
        Args:
            text: Input text
            
        Returns:
            Estimated token count
        """
        # Rough estimation: 1 token ≈ 2.5 characters
        return max(1, int(len(text) / 2.5))
    
    def _calculate_confidence(
        self,
        complexity_score: float,
        strategy: RoutingStrategy,
        model_config: ModelConfig,
    ) -> float:
        """Calculate routing confidence.
        
        Args:
            complexity_score: Task complexity
            strategy: Routing strategy
            model_config: Model configuration
            
        Returns:
            Confidence score (0-1)
        """
        base_confidence = 0.8
        
        # Adjust based on strategy match
        if strategy == RoutingStrategy.BALANCED:
            base_confidence += 0.1
        
        # Adjust based on model capabilities
        if complexity_score < 4 and model_config.model_type == ModelType.LOCAL:
            base_confidence += 0.1
        elif complexity_score >= 7 and model_config.model_type == ModelType.CLOUD:
            base_confidence += 0.1
        
        return min(1.0, base_confidence)
    
    def execute_with_fallback(
        self,
        text: str,
        execute_fn: Callable[[str, str], Any],
        context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Execute with automatic fallback.
        
        Args:
            text: Input text
            execute_fn: Function to execute (text, model_name) -> result
            context: Optional context
            
        Returns:
            Execution result with metadata
        """
        decision = self.route(text, context)
        models_to_try = [decision.selected_model]
        
        if decision.fallback_model:
            models_to_try.append(decision.fallback_model)
        
        last_error = None
        
        for model_name in models_to_try:
            try:
                start_time = time.time()
                result = execute_fn(text, model_name)
                latency_ms = int((time.time() - start_time) * 1000)
                
                # Track successful usage
                model_config = self.models.get(model_name)
                if model_config:
                    estimated_tokens = self._estimate_tokens(text)
                    cost = (estimated_tokens / 1000) * model_config.cost_per_1k_tokens
                    self.cost_tracker.track_usage(model_name, estimated_tokens, cost, latency_ms)
                
                return {
                    "success": True,
                    "result": result,
                    "model_used": model_name,
                    "decision": decision,
                    "latency_ms": latency_ms,
                    "is_fallback": model_name != decision.selected_model,
                }
                
            except Exception as e:
                logger.warning(f"Model {model_name} failed: {e}")
                last_error = e
                continue
        
        # All models failed
        return {
            "success": False,
            "error": str(last_error),
            "decision": decision,
            "models_tried": models_to_try,
        }
    
    def get_stats(self) -> dict[str, Any]:
        """Get router statistics.
        
        Returns:
            Statistics dictionary
        """
        return {
            "cost": self.cost_tracker.get_budget_status(),
            "models": {
                name: {
                    "type": config.model_type.value,
                    "cost_per_1k": config.cost_per_1k_tokens,
                    "available": config.is_available,
                }
                for name, config in self.models.items()
            },
            "strategy": self.strategy.value,
            "default_local": self.default_local,
            "default_cloud": self.default_cloud,
        }


# Global enhanced router instance
_enhanced_router_instance: Optional[EnhancedModelRouter] = None


def get_enhanced_router() -> EnhancedModelRouter:
    """Get global enhanced router instance."""
    global _enhanced_router_instance
    if _enhanced_router_instance is None:
        _enhanced_router_instance = EnhancedModelRouter()
    return _enhanced_router_instance
