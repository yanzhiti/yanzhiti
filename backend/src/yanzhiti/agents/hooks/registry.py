# -*- coding: utf-8 -*-
"""Mixin + Hook 模式系统化 —— 对标 QwenPaw 的 ``Mixin`` / ``Hook`` 体系（§13-4 延伸项）。

QwenPaw 通过 Mixin 组合行为、通过 Hook 在生命周期节点插入逻辑。本模块提供一个
轻量的生命周期 hook 注册表，供 agent / react / team 各阶段挂载自定义逻辑：

* ``HookSpec`` 定义生命周期钩子点（pre_reasoning / post_reasoning /
  pre_tool / post_tool / pre_team_dispatch / post_team_summarize ...）。
* ``register_hook(spec, fn)`` 注册；``run_hooks(spec, ctx)`` 按序执行。
* 任何 hook 抛异常都被吞掉并记日志，绝不阻断主链路。

默认启用（registry 本身常驻），但各调用点是否挂载业务 hook 由各模块自行决定。
本模块零依赖，仅依赖标准库。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger(__name__)


class HookSpec(str, Enum):
    """生命周期钩子点。"""

    PRE_REASONING = "pre_reasoning"
    POST_REASONING = "post_reasoning"
    PRE_TOOL = "pre_tool"
    POST_TOOL = "post_tool"
    PRE_TEAM_DISPATCH = "pre_team_dispatch"
    POST_TEAM_SUMMARIZE = "post_team_summarize"
    PRE_OUTPUT_GUARD = "pre_output_guard"
    POST_OUTPUT_GUARD = "post_output_guard"
    # ---- 任务级 / 会话级生命周期点（补齐 Ruflow 17 钩子体系中的业务钩子）----
    PRE_TASK = "pre_task"            # 任务开始：注入推理模式、约束
    POST_TASK = "post_task"          # 任务结束：经验回写、结果审计
    SESSION_START = "session_start"  # 会话建立：加载团队记忆/技能
    SESSION_END = "session_end"      # 会话结束：触发训练与治理审计


# 上下文对象：携带生命周期相关的可变上下文（dict 形式，hook 可就地修改）
HookFn = Callable[[dict], Any]


@dataclass
class _HookEntry:
    spec: HookSpec
    fn: HookFn
    priority: int = 0
    name: str = ""


class HookRegistry:
    """进程级 hook 注册表。"""

    def __init__(self) -> None:
        self._hooks: dict[HookSpec, list[_HookEntry]] = {}

    def register(
        self,
        spec: HookSpec,
        fn: HookFn,
        *,
        priority: int = 0,
        name: str = "",
    ) -> None:
        """注册一个生命周期 hook。"""
        entry = _HookEntry(spec=spec, fn=fn, priority=priority, name=name or getattr(fn, "__name__", "<anon>"))
        self._hooks.setdefault(spec, []).append(entry)
        self._hooks[spec].sort(key=lambda e: e.priority)
        logger.debug("[HookRegistry] registered %s hook: %s (priority=%d)", spec.value, entry.name, priority)

    def unregister(self, spec: HookSpec, name: str) -> bool:
        """按名称注销某个 hook。"""
        entries = self._hooks.get(spec)
        if not entries:
            return False
        new_entries = [e for e in entries if e.name != name]
        removed = len(entries) != len(new_entries)
        self._hooks[spec] = new_entries
        return removed

    def run(self, spec: HookSpec, ctx: dict | None = None) -> list[Any]:
        """按优先级顺序执行某钩子点的所有 hook。

        返回各 hook 的返回值列表；任何 hook 抛异常都被吞掉并记日志。
        """
        entries = self._hooks.get(spec)
        if not entries:
            return []
        ctx = ctx if ctx is not None else {}
        results: list[Any] = []
        for entry in entries:
            try:
                results.append(entry.fn(ctx))
            except Exception as exc:  # noqa: BLE001 - hook 不应阻断主链路
                logger.warning(
                    "[HookRegistry] hook %s@%s raised: %s", spec.value, entry.name, exc
                )
        return results

    def clear(self) -> None:
        self._hooks.clear()


# 进程级单例
_global_registry = HookRegistry()


def get_registry() -> HookRegistry:
    return _global_registry


def register_hook(spec: HookSpec, fn: HookFn, *, priority: int = 0, name: str = "") -> None:
    get_registry().register(spec, fn, priority=priority, name=name)


def run_hooks(spec: HookSpec, ctx: dict | None = None) -> list[Any]:
    return get_registry().run(spec, ctx)


def install_default_lifecycle_hooks() -> None:
    """安装任务/会话级生命周期业务 hook（任务边界 + 会话边界的训练/审计）。

    延迟导入 ``lifecycle`` 以避免在 registry 模块加载期产生循环依赖。
    幂等，可安全多次调用。
    """
    from .lifecycle import install_default_lifecycle_hooks as _impl
    _impl()


__all__ = [
    "HookRegistry",
    "HookSpec",
    "get_registry",
    "register_hook",
    "run_hooks",
    "install_default_lifecycle_hooks",
]
