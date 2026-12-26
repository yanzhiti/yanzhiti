"""动态管理器 - 运行时资源热替换

设计灵感来自 Autogenesis 的 DynamicManager。
支持在不停机的情况下替换 Agent 资源（Prompt/Tool/Memory）。

核心功能:
1. 资源注册与获取
2. 热替换（hot_swap）- 原子替换活跃资源
3. 回滚（rollback）- 恢复到指定版本
4. 替换历史查询
"""
from typing import Any, Dict, List, Optional
from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class SwapRecord:
    """热替换记录

    属性:
        resource_name: 资源名称
        old_version: 旧版本号
        new_version: 新版本号
        timestamp: 替换时间
        success: 是否成功
        rollback_available: 是否可回滚
    """
    resource_name: str
    old_version: str
    new_version: str
    timestamp: datetime = field(default_factory=datetime.now)
    success: bool = True
    rollback_available: bool = True


class DynamicManager:
    """动态管理器 - 运行时资源热替换

    设计灵感来自 Autogenesis 的 DynamicManager。
    支持在不停机的情况下替换 Agent 资源（Prompt/Tool/Memory）。
    """

    def __init__(self):
        self._active_resources: Dict[str, Any] = {}
        self._swap_history: List[SwapRecord] = []

    def register(self, name: str, resource: Any) -> None:
        """注册资源

        参数:
            name: 资源名称
            resource: 资源对象
        """
        self._active_resources[name] = resource

    def get(self, name: str) -> Optional[Any]:
        """获取活跃资源

        参数:
            name: 资源名称

        返回:
            资源对象，不存在则返回 None
        """
        return self._active_resources.get(name)

    def hot_swap(self, name: str, new_resource: Any, old_version: str, new_version: str) -> SwapRecord:
        """热替换资源

        参数:
            name: 资源名称
            new_resource: 新资源对象
            old_version: 旧版本号
            new_version: 新版本号

        返回:
            SwapRecord 替换记录
        """
        self._active_resources[name] = new_resource

        record = SwapRecord(
            resource_name=name,
            old_version=old_version,
            new_version=new_version,
        )
        self._swap_history.append(record)
        return record

    def rollback(self, name: str, target_version: str, resource: Any) -> bool:
        """回滚到指定版本

        参数:
            name: 资源名称
            target_version: 目标版本号
            resource: 回滚目标资源对象

        返回:
            是否成功回滚
        """
        self._active_resources[name] = resource
        record = SwapRecord(
            resource_name=name,
            old_version="current",
            new_version=target_version,
        )
        self._swap_history.append(record)
        return True

    def get_swap_history(self, name: Optional[str] = None) -> List[SwapRecord]:
        """获取替换历史

        参数:
            name: 资源名称，为 None 时返回所有历史

        返回:
            替换记录列表
        """
        if name:
            return [r for r in self._swap_history if r.resource_name == name]
        return list(self._swap_history)

    def list_active(self) -> Dict[str, Any]:
        """列出所有活跃资源

        返回:
            资源名称到资源对象的映射（副本）
        """
        return dict(self._active_resources)
