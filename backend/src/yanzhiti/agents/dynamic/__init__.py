"""Dynamic - 运行时资源热替换管理

从 Autogenesis DynamicManager 移植。

核心设计:
1. DynamicManager - 运行时资源热替换
2. SwapRecord - 热替换记录
3. 支持在不停机的情况下替换 Agent 资源（Prompt/Tool/Memory）
"""

from .manager import DynamicManager, SwapRecord

__all__ = [
    "DynamicManager",
    "SwapRecord",
]
