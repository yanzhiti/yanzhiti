"""优化器基类 - 所有优化算法的统一接口"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict
from datetime import datetime


@dataclass
class OptimizationResult:
    """优化结果"""
    success: bool
    original_content: Any
    optimized_content: Any
    improvement_score: float = 0.0
    feedback: str = ""
    iterations: int = 1
    timestamp: datetime = field(default_factory=datetime.now)
    metadata: Dict[str, Any] = field(default_factory=dict)


class BaseOptimizer(ABC):
    """优化器基类 - 所有优化算法的统一接口"""

    def __init__(self, llm_client: Any = None, **kwargs):
        self.llm_client = llm_client

    @abstractmethod
    def optimize(self, resource: Any, feedback: Dict[str, Any], **kwargs) -> OptimizationResult:
        pass

    @abstractmethod
    def name(self) -> str:
        pass

    def validate_input(self, resource: Any, feedback: Dict[str, Any]) -> bool:
        return resource is not None and feedback is not None
