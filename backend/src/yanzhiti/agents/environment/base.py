"""环境基类 - RSPL Environment 资源的标准接口

设计灵感来自 Autogenesis 的 Environment 基类，
简化为同步接口以适配 EvoAgent SDK 的轻量级设计。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class EnvironmentState:
    """环境状态

    属性:
        name: 环境名称
        state: 当前状态字典
        available_actions: 可用动作列表
        metadata: 附加元数据
    """
    name: str
    state: Dict[str, Any] = field(default_factory=dict)
    available_actions: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)


class BaseEnvironment(ABC):
    """环境基类 - RSPL Environment 资源的标准接口

    所有环境必须实现:
    - get_state: 获取当前环境状态
    - step: 执行动作，返回观察
    - reset: 重置环境
    """

    @abstractmethod
    def get_state(self) -> EnvironmentState:
        """获取当前环境状态"""
        pass

    @abstractmethod
    def step(self, action: str, **kwargs) -> Dict[str, Any]:
        """执行动作，返回观察"""
        pass

    @abstractmethod
    def reset(self) -> EnvironmentState:
        """重置环境"""
        pass

    def get_available_actions(self) -> List[str]:
        """获取可用动作列表"""
        return self.get_state().available_actions

    def is_terminal(self) -> bool:
        """检查是否到达终止状态"""
        return False
