# -*- coding: utf-8 -*-
"""常驻后台 Worker（借鉴 Ruflow/Claude Flow 的 12 个常驻 worker 范式）.

目标（来自调研对比报告"来自 Ruflow —— 工程化编排范式"第 2 条）：
  为 YanZhiTi 的 evolution/ + optimizer/ 增加 *常驻后台优化进程*，在不阻塞
  主决策链路的前提下，周期性地执行自我训练/审计/映射/优化。

提供的 Worker（覆盖 Ruflow 代表性 worker）：
  - ``UltraLearnWorker``：定期把经验沉淀为推理模式（调 PatternLearner.learn），
    相当于 Ruflow 的 ultralearn（模式学习）。
  - ``AuditWorker``：定期跑认知治理审计（证伪/红队/元认知），发现漂移。
  - ``MapWorker``：定期构建/刷新团队记忆地图与依赖关系，便于检索。
  - ``OptimizeWorker``：定期调用 optimizer 做参数微调与提示词优化。

框架：
  - :class:`BackgroundWorker`：基类，含 start/stop/run_once/心跳。
  - :class:`WorkerPool`：统一调度多个 worker（异步任务池），支持优雅退出。

所有 worker 默认 **不开启**（需显式 start），避免对存量运行产生副作用。
异常在 worker 内部捕获，绝不泄漏到主链路。
"""
from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)


class BackgroundWorker(ABC):
    """后台 worker 基类。"""

    name: str = "base"
    interval_sec: float = 60.0

    def __init__(self, interval_sec: Optional[float] = None):
        if interval_sec is not None:
            self.interval_sec = interval_sec
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self.last_run_at: float = 0.0
        self.run_count: int = 0
        self.last_error: str = ""

    @abstractmethod
    async def run_once(self) -> None:
        """执行一次后台工作（子类实现）。"""
        ...

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
                self.last_run_at = time.monotonic()
                self.run_count += 1
            except Exception as exc:  # noqa: BLE001 - worker 自愈合
                self.last_error = str(exc)
                logger.warning("[Worker:%s] run_once failed: %s", self.name, exc)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.interval_sec)
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())
        logger.info("[Worker:%s] started (interval=%.1fs)", self.name, self.interval_sec)

    async def stop(self) -> None:
        self._stop.set()
        if self._task:
            try:
                await self._task
            except Exception:  # noqa: BLE001
                pass
        logger.info("[Worker:%s] stopped (runs=%d)", self.name, self.run_count)

    def status(self) -> dict:
        return {
            "name": self.name,
            "interval_sec": self.interval_sec,
            "running": bool(self._task and not self._task.done()),
            "run_count": self.run_count,
            "last_run_at": self.last_run_at,
            "last_error": self.last_error,
        }


# ---------------------------------------------------------------------------
# 具体 Worker
# ---------------------------------------------------------------------------
class UltraLearnWorker(BackgroundWorker):
    """模式学习 worker：把经验沉淀为推理模式。"""

    name = "ultralearn"

    def __init__(self, interval_sec: float = 120.0):
        super().__init__(interval_sec)
        from ..experience.pattern_learner import get_pattern_learner
        from ..experience.store import get_experience_store
        self._learner = get_pattern_learner()
        self._store = get_experience_store()

    async def run_once(self) -> None:
        records = self._store.all_records()
        if not records:
            return
        self._learner.learn(records)


class AuditWorker(BackgroundWorker):
    """治理审计 worker：周期性对近期产出做红队对抗审查。"""

    name = "audit"
    _audit_text: str = ""  # 可由外部注入"待审计文本"（如最近产出摘要）

    def __init__(self, interval_sec: float = 180.0):
        super().__init__(interval_sec)
        try:
            from ..red_team import RedTeamCritic
            self._red_team = RedTeamCritic()
        except Exception:  # noqa: BLE001
            self._red_team = None

    async def run_once(self) -> None:
        if self._red_team is None or not getattr(self, "_audit_text", ""):
            return
        try:
            # RedTeamCritic.attack 为同步方法，直接调用（不阻塞主链路）
            result = self._red_team.attack(self._audit_text)
            if result.verdict.value == "rejected":
                logger.warning(
                    "[Worker:audit] red-team REJECTED recent output: %s",
                    result.findings[:3],
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Worker:audit] audit skipped: %s", exc)


class MapWorker(BackgroundWorker):
    """记忆地图 worker：刷新团队记忆检索缓存/索引。"""

    name = "map"

    def __init__(self, interval_sec: float = 240.0):
        super().__init__(interval_sec)
        try:
            from ...yanzhiticore.team_memory._manager import TeamMemoryManager
            self._tm = TeamMemoryManager()
        except Exception:  # noqa: BLE001
            self._tm = None

    async def run_once(self) -> None:
        # TeamMemoryManager 单例自带内存缓存（_cache），search 已利用之。
        # 此处主动触发一次全量预热（若有 warm 方法）；否则仅确认可达。
        if self._tm is None or not hasattr(self._tm, "search"):
            return
        try:
            # 以空串搜索触发缓存加载（轻量，不直接刷盘）
            await self._tm.search("*", "")
            logger.debug("[Worker:map] team-memory index warmed")
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Worker:map] warm skipped: %s", exc)


class OptimizeWorker(BackgroundWorker):
    """优化 worker：参数/提示词微调。"""

    name = "optimize"

    def __init__(self, interval_sec: float = 300.0):
        super().__init__(interval_sec)

    async def run_once(self) -> None:
        # 优化器为可选能力：若工程后续提供 optimizer 模块则启用，
        # 否则安全降级（仅记录），不引入硬依赖。
        try:
            from .optimizer import get_optimizer
            opt = get_optimizer()
            if hasattr(opt, "step"):
                opt.step()
        except Exception as exc:  # noqa: BLE001
            logger.debug("[Worker:optimize] optimizer unavailable: %s", exc)


# ---------------------------------------------------------------------------
# 调度池
# ---------------------------------------------------------------------------
class WorkerPool:
    """统一调度多个后台 worker（异步池 + 优雅退出）。"""

    def __init__(self) -> None:
        self._workers: Dict[str, BackgroundWorker] = {}

    def register(self, worker: BackgroundWorker) -> None:
        self._workers[worker.name] = worker

    def start_all(self) -> None:
        for w in self._workers.values():
            w.start()

    async def stop_all(self) -> None:
        for w in self._workers.values():
            await w.stop()

    def status(self) -> dict:
        return {name: w.status() for name, w in self._workers.items()}


def build_default_pool() -> WorkerPool:
    """构建默认 4-worker 池（ultralearn/audit/map/optimize）。"""
    pool = WorkerPool()
    pool.register(UltraLearnWorker())
    pool.register(AuditWorker())
    pool.register(MapWorker())
    pool.register(OptimizeWorker())
    return pool
