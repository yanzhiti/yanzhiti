"""优化器注册表 - 统一的优化器工厂"""
from typing import Dict, Any, Type

from .base import BaseOptimizer
from .reinforce_optimizer import ReinforceOptimizer
from .grpo_optimizer import GRPOOptimizer
from .reflection_optimizer import ReflectionOptimizer
from .textgrad_optimizer import TextGradOptimizer


# 优化器注册表
_REGISTRY: Dict[str, Type[BaseOptimizer]] = {
    "reinforce": ReinforceOptimizer,
    "reinforce++": ReinforceOptimizer,
    "grpo": GRPOOptimizer,
    "reflection": ReflectionOptimizer,
    "textgrad": TextGradOptimizer,
}


def register_optimizer(name: str, optimizer_cls: Type[BaseOptimizer]) -> None:
    """注册自定义优化器

    参数:
        name: 优化器名称
        optimizer_cls: 优化器类
    """
    _REGISTRY[name] = optimizer_cls


def get_optimizer(name: str, **kwargs: Any) -> BaseOptimizer:
    """获取优化器实例

    参数:
        name: 优化器名称
        **kwargs: 传递给优化器构造函数的参数

    返回:
        BaseOptimizer: 优化器实例

    异常:
        ValueError: 未知的优化器名称
    """
    if name not in _REGISTRY:
        available = ", ".join(sorted(_REGISTRY.keys()))
        raise ValueError(f"未知优化器 '{name}'。可用优化器: {available}")
    return _REGISTRY[name](**kwargs)


def list_optimizers() -> list:
    """列出所有可用优化器名称

    返回:
        list: 优化器名称列表
    """
    return sorted(_REGISTRY.keys())


def get_supported_optimizers() -> list:
    """获取支持的优化器列表（别名，与 list_optimizers 等价）

    返回:
        list: 优化器名称列表
    """
    return list_optimizers()


class OptimizerRegistry:
    """优化器注册表门面类

    提供类方法形式的统一访问接口，等价于模块级函数。

    用法:
        OptimizerRegistry.register("my_opt", MyOptimizer)
        opt = OptimizerRegistry.get("reinforce")
        names = OptimizerRegistry.list()
    """

    @staticmethod
    def register(name: str, optimizer_cls: Type[BaseOptimizer]) -> None:
        register_optimizer(name, optimizer_cls)

    @staticmethod
    def get(name: str, **kwargs: Any) -> BaseOptimizer:
        return get_optimizer(name, **kwargs)

    @staticmethod
    def list() -> list:
        return list_optimizers()

    @staticmethod
    def supported() -> list:
        return get_supported_optimizers()
