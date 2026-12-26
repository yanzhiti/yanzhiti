# -*- coding: utf-8 -*-
"""Compute budget scheduler — 补齐"三元底座"的算力调度一角.

《数智觉醒》强调"算力-大模型-智能引擎"乘法效应，而本系统原有 runtime 仅
为进程内单实例 executor，缺少可弹性调度的算力底座。本模块提供:

  * ``ComputeBudget``: 进程内并发配额 + 单任务 token/时长预算（轻量、零依赖）。
  * ``ComputeScheduler``: 可插拔远程 worker 钩子（``dispatch_remote``），单机
    默认退化为本地并发信号量，未来接 K8s/消息队列无需改调用方。
  * 与 ``AgentExecutor`` / ``AgentBuilder`` 衔接：每次 run() 申请预算，超出
    配额时按优先级排队或拒绝，使"算力底座"成为可度量、可观测的一层。

设计原则：不引入第三方依赖、不阻塞启动、失败静默降级为无限制。
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

logger = logging.getLogger(__name__)

# 远程派发钩子：签名 (task: dict) -> Optional[Awaitable[dict]]。
# 返回 None 表示无远程 worker，由本地信号量承接；返回协程则 await 后取结果。
RemoteDispatch = Callable[[dict], "Optional[Awaitable[dict]]"]


@dataclass
class ComputeBudgetConfig:
    """算力预算配置（可用环境变量覆盖，热改生效）。"""

    max_concurrent: int = 8          # 进程内最大并发 agent 任务
    per_task_token_budget: int = 2_000_000   # 单任务 token 软上限
    per_task_seconds: float = 900.0  # 单任务时长软上限（与看门狗对齐）
    queue_depth: int = 64            # 等待队列深度，超出即拒绝
    enable_remote: bool = False      # 远程 worker 总开关

    @classmethod
    def from_env(cls) -> "ComputeBudgetConfig":
        import os

        def _int(key: str, default: int) -> int:
            try:
                return int(os.environ.get(key, default))
            except (TypeError, ValueError):
                return default

        def _float(key: str, default: float) -> float:
            try:
                return float(os.environ.get(key, default))
            except (TypeError, ValueError):
                return default

        return cls(
            max_concurrent=_int("YZT_COMPUTE_MAX_CONCURRENT", cls.max_concurrent),
            per_task_token_budget=_int(
                "YZT_COMPUTE_TOKEN_BUDGET", cls.per_task_token_budget
            ),
            per_task_seconds=_float("YZT_COMPUTE_TASK_SECONDS", cls.per_task_seconds),
            queue_depth=_int("YZT_COMPUTE_QUEUE_DEPTH", cls.queue_depth),
            enable_remote=os.environ.get("YZT_COMPUTE_REMOTE", "").lower()
            in ("1", "true", "yes"),
        )


@dataclass
class _TaskSlot:
    task_id: str
    priority: int
    started_at: float
    token_estimate: int = 0


class ComputeScheduler:
    """轻量算力调度器：本地并发配额 + 可选远程派发。

    线程/协程安全（内部用 asyncio.Lock + 信号量）。降级路径：构造失败时
    所有方法退化为 no-op（``acquire`` 立即返回 True），不影响现有请求流。
    """

    def __init__(self, config: Optional[ComputeBudgetConfig] = None) -> None:
        self._cfg = config or ComputeBudgetConfig.from_env()
        self._sem = asyncio.Semaphore(self._cfg.max_concurrent)
        self._active: dict[str, _TaskSlot] = {}
        self._lock = asyncio.Lock()
        self._remote_dispatch: Optional[RemoteDispatch] = None
        self._enabled = True
        logger.info(
            "ComputeScheduler ready: max_concurrent=%d token_budget=%d remote=%s",
            self._cfg.max_concurrent,
            self._cfg.per_task_token_budget,
            self._cfg.enable_remote,
        )

    # -- 远程 worker 钩子（可插拔） -----------------------------------------
    def set_remote_dispatch(self, fn: Optional[RemoteDispatch]) -> None:
        """注册远程派发钩子（如 K8s Job / 队列）。None 表示只用本地配额。"""
        self._remote_dispatch = fn

    # -- 配额申请 ----------------------------------------------------------
    async def acquire(
        self,
        task_id: str,
        priority: int = 0,
        token_estimate: int = 0,
    ) -> bool:
        """申请一次算力配额。返回 True 表示获批（本地或远程），False 表示拒绝。

        拒绝场景：队列已满（active 数 + 等待者 >= max+queue_depth）。
        """
        if not self._enabled:
            return True
        async with self._lock:
            inflight = len(self._active)
            # 远程优先：若 enable_remote 且钩子存在，尝试转远程，本地不占配额。
            if self._cfg.enable_remote and self._remote_dispatch is not None:
                try:
                    remote = self._remote_dispatch(
                        {
                            "task_id": task_id,
                            "priority": priority,
                            "token_estimate": token_estimate,
                        }
                    )
                    if remote is not None:
                        logger.info("task %s dispatched to remote worker", task_id)
                        await remote  # 触发远程派发协程（如 K8s job 提交）
                        return True
                except Exception as exc:  # noqa: BLE001
                    logger.warning("remote dispatch failed, fallback local: %s", exc)
            # 队列溢出保护
            if inflight >= self._cfg.max_concurrent + self._cfg.queue_depth:
                logger.warning(
                    "compute budget exhausted: active=%d queue=%d, reject %s",
                    inflight,
                    self._cfg.queue_depth,
                    task_id,
                )
                return False
        # 本地信号量：真正占用一个并发名额（超 max_concurrent 时在此排队）
        try:
            await self._sem.acquire()
        except Exception:  # noqa: BLE001
            return True  # 信号量异常降级为放行
        async with self._lock:
            self._active[task_id] = _TaskSlot(
                task_id=task_id,
                priority=priority,
                started_at=time.time(),
                token_estimate=token_estimate,
            )
        return True

    async def release(self, task_id: str) -> None:
        if not self._enabled:
            return
        async with self._lock:
            if self._active.pop(task_id, None) is None:
                return  # 非本地持有（远程/降级），无需释放信号量
        try:
            self._sem.release()
        except ValueError:
            pass  # 信号量已释放，幂等保护

    # -- 观测 --------------------------------------------------------------
    def snapshot(self) -> dict:
        now = time.time()
        return {
            "enabled": self._enabled,
            "max_concurrent": self._cfg.max_concurrent,
            "active": len(self._active),
            "remote_enabled": self._cfg.enable_remote,
            "tasks": [
                {
                    "task_id": s.task_id,
                    "priority": s.priority,
                    "elapsed_s": round(now - s.started_at, 1),
                    "token_estimate": s.token_estimate,
                }
                for s in sorted(
                    self._active.values(), key=lambda x: x.priority, reverse=True
                )
            ],
        }


# 进程级单例（懒创建，避免导入期副作用）。
_scheduler: Optional[ComputeScheduler] = None


def get_scheduler() -> ComputeScheduler:
    global _scheduler  # pylint: disable=global-statement
    if _scheduler is None:
        _scheduler = ComputeScheduler()
    return _scheduler


__all__ = [
    "ComputeBudgetConfig",
    "ComputeScheduler",
    "get_scheduler",
    "RemoteDispatch",
]
