"""组件配置系统 - MMEngine 风格的配置组合与动态加载

设计灵感来自 Autogenesis 的 Config 系统（基于 MMEngine），
简化为纯 dataclass 实现，去除对 mmengine 的依赖。

核心概念:
- ComponentConfig: 描述一个组件的完整配置（provider + type + version + config）
- ComponentLoader: 根据 provider 字符串动态加载组件实例
- ConfigComposer: 将多个组件配置组合为完整系统配置
"""
from dataclasses import dataclass, field
from typing import Any, Dict
import json


@dataclass
class ComponentConfig:
    """组件配置 - MMEngine 风格的配置组合

    属性:
        provider: 组件的完整类路径，如 "evoagent.optimizer.ReflectionOptimizer"
        component_type: 组件类型，如 "optimizer", "agent", "tool", "memory", "environment"
        version: 配置版本号
        config: 组件初始化参数
    """
    provider: str
    component_type: str
    version: int = 1
    config: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """序列化为字典"""
        return {
            "provider": self.provider,
            "component_type": self.component_type,
            "version": self.version,
            "config": self.config,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ComponentConfig":
        """从字典反序列化"""
        return cls(
            provider=data["provider"],
            component_type=data["component_type"],
            version=data.get("version", 1),
            config=data.get("config", {}),
        )


class ComponentLoader:
    """动态加载组件（基于 provider 字符串 importlib）"""

    @staticmethod
    def load(config: ComponentConfig) -> Any:
        """根据配置动态加载组件

        参数:
            config: 组件配置

        返回:
            组件实例
        """
        import importlib
        module_path, class_name = config.provider.rsplit(".", 1)
        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)
        return cls(**config.config)

    @staticmethod
    def dump(instance: Any) -> ComponentConfig:
        """将组件实例导出为配置

        参数:
            instance: 组件实例

        返回:
            ComponentConfig
        """
        module = instance.__class__.__module__
        name = instance.__class__.__name__
        return ComponentConfig(
            provider=f"{module}.{name}",
            component_type="unknown",
        )


class ConfigComposer:
    """配置组合器 - 组合多个组件配置为一个完整的系统配置"""
    def __init__(self):
        self.components: Dict[str, ComponentConfig] = {}

    def add(self, name: str, config: ComponentConfig) -> "ConfigComposer":
        """添加组件配置（支持链式调用）"""
        self.components[name] = config
        return self

    def remove(self, name: str) -> "ConfigComposer":
        """移除组件配置（支持链式调用）"""
        self.components.pop(name, None)
        return self

    def build(self) -> Dict[str, Any]:
        """构建完整配置"""
        return {
            name: config.to_dict()
            for name, config in self.components.items()
        }

    def to_json(self) -> str:
        """导出为 JSON 字符串"""
        return json.dumps(self.build(), indent=2, ensure_ascii=False)

    @classmethod
    def from_json(cls, json_str: str) -> "ConfigComposer":
        """从 JSON 字符串导入"""
        composer = cls()
        data = json.loads(json_str)
        for name, config_dict in data.items():
            composer.add(name, ComponentConfig.from_dict(config_dict))
        return composer
