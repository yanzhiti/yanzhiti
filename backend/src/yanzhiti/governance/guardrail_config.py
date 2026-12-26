# -*- coding: utf-8 -*-
"""Guardrail 声明式配置 —— 对标 OpenAI SDK 的 ``Guardrail`` 配置化（§4-2 延伸项）。

OpenAI SDK 的 Guardrail 允许用统一的配置对象声明「在哪些阶段触发、命中后
做什么动作」。本模块把既有 ``GovernanceRule`` 的 glob 匹配机制扩展为可声明
``on_output`` 动作的护栏配置：

* 一条 ``GuardrailConfig`` 绑定一个匹配规则（工具名 / 会话 glob）和一个
  触发阶段（``on_output`` / ``on_tool_call``）。
* 命中后可执行动作：``rewrite``（走语义护栏改写）、``deny``（拦截）、
  ``flag``（仅记录）。
* 配置来自环境变量 ``YANZHITI_GUARDRAIL_CONFIG``（JSON 数组），默认关闭。

默认不启用：仅当环境变量存在且可解析时才生效，任何异常都被吞掉以免阻断
主链路。
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

_GUARDRAIL_CONFIG_ENV = "YANZHITI_GUARDRAIL_CONFIG"
_GUARDRAIL_ENABLED_ENV = "YANZHITI_GUARDRAIL_CONFIG_ENABLED"


class GuardrailTrigger(str, Enum):
    """护栏触发阶段。"""

    ON_OUTPUT = "on_output"
    ON_TOOL_CALL = "on_tool_call"


class GuardrailAction(str, Enum):
    """命中后执行的动作。"""

    REWRITE = "rewrite"  # 走语义护栏改写输出
    DENY = "deny"        # 拦截（拒绝输出）
    FLAG = "flag"        # 仅记录，不阻断


@dataclass
class GuardrailConfig:
    """一条声明式护栏配置。"""

    name: str
    trigger: GuardrailTrigger = GuardrailTrigger.ON_OUTPUT
    action: GuardrailAction = GuardrailAction.REWRITE
    # 命中的工具名 glob（如 ["code*", "bash"]）；空表示匹配所有工具
    tool_glob: list[str] = field(default_factory=list)
    # 命中的会话 id glob；空表示匹配所有会话
    session_glob: list[str] = field(default_factory=list)
    # rewrite 动作使用的语义护栏规则名（对应 semantic_detectors 的注册规则）
    detector: str = ""
    enabled: bool = True

    def matches_tool(self, tool_name: str) -> bool:
        if not self.tool_glob:
            return True
        name = (tool_name or "").lower()
        for pat in self.tool_glob:
            pat = pat.lower()
            if "*" in pat:
                prefix = pat.rstrip("*")
                if name.startswith(prefix):
                    return True
            elif name == pat:
                return True
        return False

    def matches_session(self, session_id: str) -> bool:
        if not self.session_glob:
            return True
        sid = str(session_id or "")
        for pat in self.session_glob:
            if "*" in pat:
                prefix = pat.rstrip("*")
                if sid.startswith(prefix):
                    return True
            elif sid == pat:
                return True
        return False


def is_enabled() -> bool:
    """Guardrail 声明式配置是否启用（默认关闭）。"""
    return EnvVarLoader.get_bool(_GUARDRAIL_ENABLED_ENV, False)


def load_configs() -> list[GuardrailConfig]:
    """从环境变量加载护栏配置；任何解析失败都返回空列表（不阻断）。"""
    if not is_enabled():
        return []
    raw = os.environ.get(_GUARDRAIL_CONFIG_ENV)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        logger.warning("[GuardrailConfig] 环境变量 %s 不是合法 JSON", _GUARDRAIL_CONFIG_ENV)
        return []
    if not isinstance(data, list):
        return []
    configs: list[GuardrailConfig] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            cfg = GuardrailConfig(
                name=str(item.get("name", "") or f"guardrail-{len(configs)}"),
                trigger=GuardrailTrigger(str(item.get("trigger", "on_output"))),
                action=GuardrailAction(str(item.get("action", "rewrite"))),
                tool_glob=list(item.get("tool_glob", []) or []),
                session_glob=list(item.get("session_glob", []) or []),
                detector=str(item.get("detector", "") or ""),
                enabled=bool(item.get("enabled", True)),
            )
            if cfg.enabled:
                configs.append(cfg)
        except (ValueError, TypeError):
            logger.warning("[GuardrailConfig] 跳过非法配置项: %r", item)
            continue
    return configs


def resolve_action(
    configs: list[GuardrailConfig],
    *,
    trigger: GuardrailTrigger,
    tool_name: str = "",
    session_id: str = "",
) -> GuardrailConfig | None:
    """从配置列表里选出第一个命中当前上下文的护栏。

    Returns:
        命中的 :class:`GuardrailConfig`，未命中返回 ``None``。
    """
    for cfg in configs:
        if cfg.trigger != trigger:
            continue
        if not cfg.matches_tool(tool_name):
            continue
        if not cfg.matches_session(session_id):
            continue
        return cfg
    return None


__all__ = [
    "GuardrailAction",
    "GuardrailConfig",
    "GuardrailTrigger",
    "is_enabled",
    "load_configs",
    "resolve_action",
]
