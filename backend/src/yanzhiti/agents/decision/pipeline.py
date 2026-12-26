# -*- coding: utf-8 -*-
"""决策管道基础设施 — 借鉴 xingzierai-evoplatform 的 DecisionBus (v3 Pipeline)。

原仓库 ``evoagent-sdk/evoagent/decision_bus/core.py`` 提供一套可组合的
``DecisionStage`` 管道 + ``DecisionContext`` 贯穿 + ``CircuitBreaker`` 熔断 +
``StageMetric`` 阶段度量。本模块**仅移植其通用管道骨架**（去掉对 world_model /
market / economy 的重依赖），作为 YANZHITI 的可复用决策基础设施。

核心价值（相对散落的 if/else 路由）：
    - 可组合：每个决策环节是一个 Stage，单独可测、可插拔。
    - 可观测：每个 Stage 产出 StageMetric（耗时/成功/错误），便于定位瓶颈。
    - 健壮：非 critical 的 Stage 异常被吞掉并继续；CircuitBreaker 防雪崩。

典型用法（以场景路由为例）见 ``agents/scenario_router.py`` 的 Pipeline 实现。

兼容 Python 3.8+。
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class StageMetric:
    """单个阶段的度量。"""

    name: str
    duration_ms: float
    success: bool = True
    error: str = ""


@dataclass
class DecisionContext:
    """决策上下文 — 在管道各 Stage 间传递，所有中间结果挂在上面。"""

    context: dict = field(default_factory=dict)   # 原始用户上下文
    result: Any = None                              # 最终决策结果
    aborted: bool = False                           # 是否有 Stage 置位中止
    abort_reason: str = ""
    start_time: float = field(default_factory=time.monotonic)
    stage_metrics: List[StageMetric] = field(default_factory=list)

    def add_metric(self, name: str, duration_ms: float, success: bool = True, error: str = "") -> None:
        self.stage_metrics.append(StageMetric(name, duration_ms, success, error))

    def abort(self, reason: str) -> None:
        self.aborted = True
        self.abort_reason = reason

    def total_duration_ms(self) -> float:
        return (time.monotonic() - self.start_time) * 1000


class DecisionStage(ABC):
    """决策管道阶段 — 可组合、可独立测试。

    ``critical=True`` 时异常会向上抛出（终止管道）；
    ``critical=False`` 时异常被记录为失败度量并继续后续 Stage。
    """

    @property
    def critical(self) -> bool:
        return True

    @abstractmethod
    async def process(self, ctx: DecisionContext) -> DecisionContext:
        ...


class CircuitBreaker:
    """熔断器 — 连续失败后自动熔断，防止故障级联雪崩。

    移植自 decision_bus.core.CircuitBreaker，零依赖。
    """

    def __init__(self, failure_threshold: int = 5, recovery_timeout: float = 60.0):
        self._failure_count = 0
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._last_failure_time = 0.0
        self._state = "closed"  # closed / open / half-open

    @property
    def is_open(self) -> bool:
        if self._state == "open":
            if time.monotonic() - self._last_failure_time > self._recovery_timeout:
                self._state = "half-open"
                return False
            return True
        return False

    def record_success(self) -> None:
        self._failure_count = 0
        self._state = "closed"

    def record_failure(self) -> None:
        self._failure_count += 1
        self._last_failure_time = time.monotonic()
        if self._failure_count >= self._failure_threshold:
            self._state = "open"

    @property
    def state(self) -> str:
        return self._state

    def get_stats(self) -> dict:
        return {
            "state": self._state,
            "failure_count": self._failure_count,
            "failure_threshold": self._failure_threshold,
        }


class DecisionPipeline:
    """可组合的异步决策管道。

    按顺序执行各 Stage，收集 StageMetric；非 critical Stage 异常被吞并继续。
    提供 ``run_sync`` 包装（内部用 asyncio.run），便于非 async 调用方使用。
    支持可选 ``event_bus`` 参数，自动发出阶段开始/结束/失败事件。

    >>> pipe = DecisionPipeline([S1(), S2()])
    >>> ctx = await pipe.run(DecisionContext(context={"x": 1}))
    """

    def __init__(self, stages: List[DecisionStage], name: str = "decision",
                 event_bus: Optional[Any] = None):
        self._stages = stages
        self._name = name
        self._event_bus = event_bus

    def _emit_event(self, event_type: str, data: Any, source: str = "") -> None:
        """安全发射事件 — 有 event_bus 且非空则发射，否则静默。

        在已运行的事件循环中用 ``create_task`` 异步发射；
        无运行循环时同步 ``run_until_complete`` 发射。
        任何异常被吞掉，确保事件发射不影响主决策流程。
        """
        if self._event_bus is None:
            return
        try:
            import asyncio
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None and loop.is_running():
                loop.create_task(
                    self._event_bus.emit(event_type, data, source)
                )
            else:
                # 没有运行中的循环（run_sync 路径或测试），同步执行
                if loop is None:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                loop.run_until_complete(
                    self._event_bus.emit(event_type, data, source)
                )
        except Exception:
            pass  # 事件发射失败不影响主流程

    @property
    def name(self) -> str:
        return self._name

    async def run(self, ctx: Optional[DecisionContext] = None) -> DecisionContext:
        if ctx is None:
            ctx = DecisionContext()
        self._emit_event("pipeline_start", {"name": self._name}, self._name)
        for stage in self._stages:
            stage_name = type(stage).__name__
            start = time.monotonic()
            self._emit_event("stage_start", {"stage": stage_name}, self._name)
            try:
                if stage.critical:
                    ctx = await stage.process(ctx)
                else:
                    try:
                        ctx = await stage.process(ctx)
                    except Exception as e:  # noqa: BLE001
                        logger.warning(
                            "DecisionPipeline[%s]: non-critical stage %s failed: %s",
                            self._name, stage_name, e,
                        )
                        ctx.add_metric(stage_name, (time.monotonic() - start) * 1000,
                                       success=False, error=str(e))
                        self._emit_event("stage_failed",
                                         {"stage": stage_name, "error": str(e)},
                                         self._name)
                        continue
            except Exception as e:  # noqa: BLE001
                dur = (time.monotonic() - start) * 1000
                logger.error(
                    "DecisionPipeline[%s]: stage %s raised (critical): %s",
                    self._name, stage_name, e,
                )
                ctx.add_metric(stage_name, dur, success=False, error=str(e))
                ctx.abort(f"stage {stage_name} failed: {e}")
                self._emit_event("pipeline_aborted",
                                 {"stage": stage_name, "error": str(e)},
                                 self._name)
                break
            dur = (time.monotonic() - start) * 1000
            ctx.add_metric(stage_name, dur, success=True)
            self._emit_event("stage_done",
                             {"stage": stage_name, "duration_ms": dur},
                             self._name)
            if ctx.aborted:
                self._emit_event("pipeline_aborted",
                                 {"reason": ctx.abort_reason},
                                 self._name)
                break
        self._emit_event("pipeline_done",
                         {"name": self._name, "aborted": ctx.aborted,
                          "total_metrics": len(ctx.stage_metrics)},
                         self._name)
        return ctx

    def run_sync(self, ctx: Optional[DecisionContext] = None) -> DecisionContext:
        import asyncio

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None and loop.is_running():
            # 已在事件循环中，不可用 asyncio.run — 用新线程跑独立的 loop
            import concurrent.futures

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    lambda: asyncio.run(self.run(ctx))
                )
                return future.result()
        return asyncio.run(self.run(ctx))


__all__ = [
    "StageMetric",
    "DecisionContext",
    "DecisionStage",
    "CircuitBreaker",
    "DecisionPipeline",
]
