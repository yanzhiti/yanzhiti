"""Config - 组件配置系统

从 Autogenesis MMEngine 风格配置系统移植。

核心设计:
1. ComponentConfig - 单个组件的配置描述（provider + type + version + config）
2. ComponentLoader - 根据 provider 字符串动态加载组件（importlib）
3. ConfigComposer - 组合多个组件配置为完整系统配置
"""

from .component import ComponentConfig, ComponentLoader, ConfigComposer

__all__ = [
    "ComponentConfig",
    "ComponentLoader",
    "ConfigComposer",
]
