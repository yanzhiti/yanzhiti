"""Optimizer - Agent 组件优化算法集合

从 Autogenesis Optimizer 模块移植，适配 EvoAgent SDK。

包含:
- BaseOptimizer: 优化器基类（统一接口）
- ReinforceOptimizer: Reinforce++ 策略梯度优化（sync）
- GRPOOptimizer: Group Relative Policy Optimization（sync）
- ReflectionOptimizer: 基于反思的改进（async）
- TextGradOptimizer: 基于文本梯度的优化（async）
- OptimizerRegistry: 优化器注册表与工厂

核心设计:
1. 所有优化器共享 OptimizationResult 返回类型
2. RL 优化器（reinforce/grpo）支持 sync 调用
3. LLM 优化器（reflection/textgrad）使用 async（与 ModelManager 解耦）
4. 通过 register_optimizer/get_optimizer 统一访问
"""
from .base import BaseOptimizer, OptimizationResult
from .reinforce_optimizer import ReinforceOptimizer, ReinforceConfig
from .grpo_optimizer import GRPOOptimizer, GRPOConfig
from .reflection_optimizer import ReflectionOptimizer, ReflectionHypothesis
from .textgrad_optimizer import TextGradOptimizer, TextGradient
from .registry import (
    OptimizerRegistry,
    register_optimizer,
    get_optimizer,
    list_optimizers,
    get_supported_optimizers,
)

__all__ = [
    "BaseOptimizer",
    "OptimizationResult",
    "ReinforceOptimizer",
    "ReinforceConfig",
    "GRPOOptimizer",
    "GRPOConfig",
    "ReflectionOptimizer",
    "ReflectionHypothesis",
    "TextGradOptimizer",
    "TextGradient",
    "OptimizerRegistry",
    "register_optimizer",
    "get_optimizer",
    "list_optimizers",
    "get_supported_optimizers",
]
