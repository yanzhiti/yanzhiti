"""Environment - 环境基类与具体实现

从 Autogenesis Environment Context Protocol (ECP) 移植的环境管理模块。

核心设计:
1. BaseEnvironment 定义环境的标准接口: get_state, step, reset
2. FilesystemEnvironment 提供文件系统操作环境（沙箱安全）
3. BrowserEnvironment 提供 Web 浏览器操作环境（URL 白名单 + 速率限制）
4. EnvironmentState 统一环境状态表示
"""

from .base import BaseEnvironment, EnvironmentState
from .filesystem_env import FilesystemEnvironment
from .browser_env import BrowserEnvironment

__all__ = [
    "BaseEnvironment",
    "EnvironmentState",
    "FilesystemEnvironment",
    "BrowserEnvironment",
]
