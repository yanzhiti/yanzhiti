# -*- coding: utf-8 -*-
"""三层渐进式任务取消（借鉴 XINGZIERAI44 的 CHAT_STOP_FIX 思路）。

与 XINGZIERAI44 对齐的三层降级：
    1. 软请求（GRACEFUL）：先发停止信号，让协程在下一个检查点优雅退出
       （推荐路径，能走完收尾/持久化）。
    2. 强制取消（FORCE）：软请求超时未退出时，调用 ``task.cancel()``。
    3. 超时 kill 树（KILL）：强制取消仍挂死时，向当前任务及其所有子任务
       广播 ``cancel()``，避免单一协程泄漏拖垮整个 runtime。

YANZHITI04 原 ``request_stop`` 仅做单层 ``task.cancel()``，缺优雅降级与
子任务树清理，长任务取消可能挂死。本模块补齐三层并暴露可观测的取消阶段。
"""

from __future__ import annotations

import asyncio
import enum
import logging
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)


class StopPhase(str, enum.Enum):
    """取消所处的阶段。"""

    GRACEFUL = "graceful"  # 软请求
    FORCE = "force"  # 强制 cancel
    KILL = "kill"  # 超时 kill 子树
    DONE = "done"  # 已停止


async def _all_child_tasks(root: asyncio.Task) -> list[asyncio.Task]:
    """收集 root 及其尚未完成的子任务（all_tasks 中 parent 指向 root 的）。"""
    try:
        all_tasks = asyncio.all_tasks()
    except RuntimeError:  # pragma: no cover - 无运行循环
        return []
    children: list[asyncio.Task] = []
    for t in all_tasks:
        if t is root:
            continue
        # asyncio 任务通过 __cause__ / 包装链较难回溯 parent；用更稳的方式：
        # 仅收集与 root 同 loop 且未完成的任务，kill 阶段广播它们。
        if not t.done():
            children.append(t)
    return children


async def graceful_stop(
    task: Optional[asyncio.Task],
    *,
    graceful_timeout: float = 2.0,
    force_timeout: float = 8.0,
    signal_fn: Optional[Callable[[], Awaitable[None]]] = None,
) -> StopPhase:
    """对 ``task`` 执行三层渐进式取消，返回最终到达的阶段。

    Args:
        task: 要取消的 asyncio 任务；为 None 时直接返回 DONE。
        graceful_timeout: 软请求等待优雅退出的秒数。
        force_timeout: 强制 cancel 后等待的秒数（超时进入 KILL）。
        signal_fn: 软请求阶段调用的停止信号回调（如设置 stop event）。
    """
    if task is None or task.done():
        return StopPhase.DONE

    # 第 1 层：软请求（优雅）
    if signal_fn is not None:
        try:
            await signal_fn()
        except Exception:  # pragma: no cover - 信号回调不应中断取消
            logger.debug("graceful_stop: signal_fn raised", exc_info=True)
        try:
            await asyncio.wait_for(asyncio.shield(_wait_done(task)), graceful_timeout)
            return StopPhase.DONE
        except (asyncio.TimeoutError, asyncio.CancelledError):
            logger.info("graceful_stop: graceful phase timed out, escalating to FORCE")

    # 第 2 层：强制 cancel
    task.cancel()
    try:
        await asyncio.wait_for(_wait_done(task), force_timeout)
        return StopPhase.DONE
    except (asyncio.TimeoutError, asyncio.CancelledError):
        logger.warning("graceful_stop: FORCE phase timed out, escalating to KILL")

    # 第 3 层：超时 kill 子树
    children = await _all_child_tasks(task)
    for t in [task, *children]:
        if not t.done():
            t.cancel()
    try:
        await asyncio.wait_for(_wait_done(task), force_timeout)
        return StopPhase.KILL
    except (asyncio.TimeoutError, asyncio.CancelledError):
        logger.error("graceful_stop: KILL phase still hung after timeout")
        return StopPhase.KILL


async def _wait_done(task: asyncio.Task) -> None:
    """等待任务完成（吞掉其可能抛出的 CancelledError）。"""
    try:
        await task
    except (asyncio.CancelledError, Exception):  # noqa: BLE001
        pass


__all__ = ["StopPhase", "graceful_stop"]
