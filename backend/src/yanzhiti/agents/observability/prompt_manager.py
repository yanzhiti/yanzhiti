"""EvoAgent Prompt Manager - Prompt 版本管理与 A/B 测试

灵感来自 LangFuse Prompt Management，提供：
- Prompt 版本控制
- 模板编译（f-string 风格变量替换）
- A/B 测试支持（多版本变体）
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional
import uuid
import string


@dataclass
class Prompt:
    """Prompt 数据模型
    
    属性:
        id: 唯一标识（UUID）
        name: prompt 名称
        template: prompt 模板（支持 {variable} 风格的变量）
        version: 版本号
        config: 配置（temperature, max_tokens 等）
        created_at: 创建时间
        labels: 标签列表（用于 A/B 测试区分变体）
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    template: str = ""
    version: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=datetime.now)
    labels: list[str] = field(default_factory=list)
    
    def to_dict(self) -> dict[str, Any]:
        """将 prompt 序列化为字典"""
        return {
            "id": self.id,
            "name": self.name,
            "template": self.template,
            "version": self.version,
            "config": self.config,
            "created_at": self.created_at.isoformat(),
            "labels": self.labels,
        }
    
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Prompt":
        """从字典反序列化创建 prompt"""
        return cls(
            id=data.get("id", str(uuid.uuid4())),
            name=data["name"],
            template=data["template"],
            version=data["version"],
            config=data.get("config", {}),
            created_at=datetime.fromisoformat(data["created_at"]) if "created_at" in data else datetime.now(),
            labels=data.get("labels", []),
        )


class PromptManager:
    """Prompt 管理器 - 提供 prompt 版本管理和 A/B 测试支持
    
    核心功能:
        - 创建和管理 prompt 版本
        - 模板编译（变量替换）
        - A/B 测试支持（多版本变体）
        - 线程安全
    
    用法示例:
        pm = PromptManager()
        
        # 创建 prompt
        pm.create_prompt(
            name="summarizer",
            template="请总结以下内容:\\n{text}",
            version="v1",
            config={"temperature": 0.7},
            labels=["baseline"]
        )
        
        # 创建 A/B 测试变体
        pm.create_prompt(
            name="summarizer",
            template="用简洁的语言总结:\\n{text}",
            version="v2",
            config={"temperature": 0.3},
            labels=["variant_a"]
        )
        
        # 获取 prompt
        prompt = pm.get_prompt("summarizer", "v1")
        
        # 编译 prompt（替换变量）
        compiled = pm.compile_prompt("summarizer", "v1", {"text": "这是一段长文本..."})
        
        # 列出所有 prompt
        prompts = pm.list_prompts()
        
        # 更新 prompt
        pm.update_prompt("summarizer", "v1", template="新的模板")
        
        # 删除 prompt
        pm.delete_prompt("summarizer", "v2")
    """
    
    def __init__(self):
        self._lock = threading.RLock()
        # 存储结构: {name: {version: Prompt}}
        self._prompts: dict[str, dict[str, Prompt]] = {}
    
    def create_prompt(
        self,
        name: str,
        template: str,
        version: str,
        config: Optional[dict[str, Any]] = None,
        labels: Optional[list[str]] = None,
    ) -> str:
        """创建新的 prompt
        
        参数:
            name: prompt 名称
            template: prompt 模板
            version: 版本号
            config: 配置（temperature, max_tokens 等）
            labels: 标签列表（用于 A/B 测试）
        
        返回:
            prompt ID
        
        异常:
            ValueError: 当同一 name+version 已存在时
        """
        prompt = Prompt(
            name=name,
            template=template,
            version=version,
            config=config or {},
            labels=labels or [],
        )
        with self._lock:
            if name not in self._prompts:
                self._prompts[name] = {}
            if version in self._prompts[name]:
                raise ValueError(f"Prompt {name} 版本 {version} 已存在")
            self._prompts[name][version] = prompt
        return prompt.id
    
    def get_prompt(self, name: str, version: str) -> Prompt:
        """获取指定版本的 prompt
        
        参数:
            name: prompt 名称
            version: 版本号
        
        返回:
            Prompt 对象
        
        异常:
            ValueError: 当 prompt 不存在时
        """
        with self._lock:
            if name not in self._prompts or version not in self._prompts[name]:
                raise ValueError(f"Prompt {name} 版本 {version} 不存在")
            return self._prompts[name][version]
    
    def list_prompts(self, name: Optional[str] = None) -> list[Prompt]:
        """列出所有 prompt 或指定名称的 prompt
        
        参数:
            name: prompt 名称（可选，用于过滤）
        
        返回:
            Prompt 列表
        """
        with self._lock:
            if name is not None:
                if name not in self._prompts:
                    return []
                return list(self._prompts[name].values())
            else:
                result = []
                for name_prompts in self._prompts.values():
                    result.extend(name_prompts.values())
                return result
    
    def update_prompt(
        self,
        name: str,
        version: str,
        template: Optional[str] = None,
        config: Optional[dict[str, Any]] = None,
        labels: Optional[list[str]] = None,
    ) -> str:
        """更新指定版本 prompt 的模板和配置
        
        参数:
            name: prompt 名称
            version: 版本号
            template: 新的模板（可选）
            config: 新的配置（可选）
            labels: 新的标签（可选）
        
        返回:
            prompt ID
        
        异常:
            ValueError: 当 prompt 不存在时
        """
        with self._lock:
            if name not in self._prompts or version not in self._prompts[name]:
                raise ValueError(f"Prompt {name} 版本 {version} 不存在")
            prompt = self._prompts[name][version]
            if template is not None:
                prompt.template = template
            if config is not None:
                prompt.config = config
            if labels is not None:
                prompt.labels = labels
            return prompt.id
    
    def delete_prompt(self, name: str, version: str) -> bool:
        """删除指定版本的 prompt
        
        参数:
            name: prompt 名称
            version: 版本号
        
        返回:
            是否成功删除
        """
        with self._lock:
            if name not in self._prompts or version not in self._prompts[name]:
                return False
            del self._prompts[name][version]
            # 如果该 name 下没有版本了，删除整个 name
            if not self._prompts[name]:
                del self._prompts[name]
            return True
    
    def compile_prompt(self, name: str, version: str, variables: dict[str, Any]) -> str:
        """编译 prompt 模板，替换变量
        
        使用 Python string.Formatter 进行变量替换，支持 {variable} 风格。
        
        参数:
            name: prompt 名称
            version: 版本号
            variables: 变量字典
        
        返回:
            编译后的 prompt 字符串
        
        异常:
            ValueError: 当 prompt 不存在或变量缺失时
        """
        prompt = self.get_prompt(name, version)
        template = prompt.template
        
        # 检查所有变量是否都已提供
        formatter = string.Formatter()
        required_vars = {field_name for _, field_name, _, _ in formatter.parse(template) if field_name is not None}
        missing_vars = required_vars - set(variables.keys())
        if missing_vars:
            raise ValueError(f"缺少变量: {', '.join(missing_vars)}")
        
        return template.format(**variables)
    
    def get_latest_version(self, name: str) -> Optional[str]:
        """获取指定 prompt 的最新版本
        
        参数:
            name: prompt 名称
        
        返回:
            最新版本号，如果没有则返回 None
        """
        with self._lock:
            if name not in self._prompts or not self._prompts[name]:
                return None
            # 按创建时间排序，返回最新的
            prompts = list(self._prompts[name].values())
            prompts.sort(key=lambda p: p.created_at, reverse=True)
            return prompts[0].version
    
    def get_ab_variants(self, name: str) -> list[Prompt]:
        """获取指定 prompt 的所有 A/B 测试变体
        
        参数:
            name: prompt 名称
        
        返回:
            所有变体列表
        """
        return self.list_prompts(name)
    
    def clear(self) -> None:
        """清空所有 prompt 数据"""
        with self._lock:
            self._prompts.clear()
