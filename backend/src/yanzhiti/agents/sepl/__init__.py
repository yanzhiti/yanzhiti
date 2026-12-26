# -*- coding: utf-8 -*-
"""SEPL - Self-Evolution Protocol Layer 自进化协议层.

移植自 Autogenesis 进化操作符系统。

核心设计原则:
1. 每个进化操作符是独立的代数元素，可以组合使用
2. 操作符遵循: Reflect → Select → Improve → Evaluate → Commit 的代数链
3. 每个操作符具有 execute() 和 validate() 两个接口
4. 完整的操作追踪（EvolutionTrace）支持审计和回滚

Example:
    >>> from yanzhiti.agents.sepl import SEPLEvolutionLoop
    >>> loop = SEPLEvolutionLoop()
    >>> result = loop.evolve(
    ...     failure_context={"error": "tool failed"},
    ...     candidates=[{"name": "p1", "evolvable": True, "failure_count": 1}],
    ...     validation_set=[{"case": 1}],
    ...     current_version="v1.0.0",
    ... )
    >>> result.success in (True, False)
    True
"""
from .operators import (
    EvolutionOperator,
    EvolutionTrace,
    EvolutionOperatorBase,
    ReflectOperator,
    SelectOperator,
    ImproveOperator,
    EvaluateOperator,
    CommitOperator,
    RollbackOperator,
)
from .loop import (
    EvolutionResult,
    SEPLEvolutionLoop,
)

__all__ = [
    "EvolutionOperator",
    "EvolutionTrace",
    "EvolutionOperatorBase",
    "ReflectOperator",
    "SelectOperator",
    "ImproveOperator",
    "EvaluateOperator",
    "CommitOperator",
    "RollbackOperator",
    "EvolutionResult",
    "SEPLEvolutionLoop",
]
