# -*- coding: utf-8 -*-
"""Agent execution driver.

Drives ``agent.reply_stream(inputs=msgs)`` with heartbeat wrapping
and delegates each ``EventType`` event to ``Envelope.translate_event()``.
"""

from __future__ import annotations

import logging
import time
from typing import Any, AsyncGenerator

from .envelope import Envelope
from .heartbeat import (
    _iter_with_heartbeat,
    _HEARTBEAT_TICK,
    HEARTBEAT_INTERVAL_SECONDS,
)
from .watchdog import StreamWatchdog, WatchdogConfig
from .compute_budget import get_scheduler
from ..governance.sustainability import SustainabilityProbe

logger = logging.getLogger(__name__)

# 真实事件路径的看门狗致命检查节流参数（见 run() 内注释）。
# 逐 token 高频事件不必每次全量判定 is_fatal()；用「每 N 个事件」或「距上次
# 检查超过 X 秒」双阈值触发，保证 absolute_max 判定精度最坏被推迟 X 秒
# （默认 0.5s），对 900s 总安全网可忽略。
_WATCHDOG_CHECK_EVERY_N_EVENTS = 64
_WATCHDOG_CHECK_MAX_INTERVAL_SECONDS = 0.5


class AgentExecutor:
    """Execute the agent's reply stream and translate
    events into SSE envelopes.

    One instance per ``Runtime.run()`` invocation.  The executor owns the
    heartbeat wrapper but not the agent itself (that belongs to the
    ``HookContext``).
    """

    def __init__(self, agent: Any, envelope: Envelope) -> None:
        self._agent = agent
        self._envelope = envelope
        # 算力预算与可持续探针：补"三元底座"的算力调度 + 绿色维度。
        self._task_id = f"exec-{id(agent)}-{int(time.time() * 1000)}"
        self._sus = SustainabilityProbe()
        # AEGIS 自进化引擎钩子（no_raise，不影响主链路）
        self._evo_engine: Any = None
        self._session_id: str = ""
        self._turn_id_counter: int = 0
        try:
            import sys, os as _os
            _src = _os.path.join(_os.path.dirname(__file__), '..', '..', '..', 'auto_evolve')
            if _src not in sys.path:
                sys.path.insert(0, _os.path.dirname(_src))
            from auto_evolve.engine.orchestrator import get_engine
            # 检查是否启用
            try:
                from yanzhiti.config.config import YanzhitiConfig
                cfg = YanzhitiConfig()
                if cfg.enable_auto_evolve:
                    self._evo_engine = get_engine()
                    logger.info("AEGIS 自进化引擎已注入 AgentExecutor")
            except Exception:
                pass
        except Exception:
            pass

    @staticmethod
    def _is_tool_event(event: Any) -> bool:
        """粗略判定事件是否为工具调用/执行（用于看门狗切换致命上限）。"""
        name = type(event).__name__.lower()
        et = getattr(event, "event_type", "") or ""
        et = et.lower() if isinstance(et, str) else ""
        return "tool" in name or "tool_call" in et or "tool_exec" in et

    async def run(
        self,
        msgs: list[Any],
    ) -> AsyncGenerator[Any, None]:
        """Drive ``agent.reply_stream`` and yield SSE envelope objects.

        Wraps the raw event stream with ``_iter_with_heartbeat`` so long
        idle periods (e.g. tool-guard approval waits) emit keep-alive
        envelopes instead of letting the connection drop.  A ``StreamWatchdog``
        adds layered fatal timeouts (tool vs model idle) and stall notices so a
        stuck model/tool cannot hang the connection forever (借鉴 XINGZIERAI51
        process_message_stream 看门狗).
        """
        watchdog = StreamWatchdog(WatchdogConfig.from_env())

        # 算力预算申请（差距修复1：三元底座的算力调度一角）。
        scheduler = get_scheduler()
        acquired = await scheduler.acquire(self._task_id, priority=0)
        if not acquired:
            logger.error("compute budget exhausted, reject task %s", self._task_id)
            raise RuntimeError("compute budget exhausted: too many concurrent tasks")

        # 可持续探针启动（差距修复4：绿色维度采集）。
        self._sus.start()
        try:
            agent_iter = self._agent.reply_stream(inputs=msgs).__aiter__()
            # 真实事件计数 + 上次致命检查时刻：用于对逐 token 高频事件节流
            # is_fatal() 调用（见下方真实事件分支注释）。
            event_count = 0
            last_fatal_check = time.monotonic()
            async for event in _iter_with_heartbeat(
                agent_iter,
                HEARTBEAT_INTERVAL_SECONDS,
            ):
                if event is _HEARTBEAT_TICK:
                    # 心跳 tick 不再刷新看门狗活动（不再调用 mark_activity）。
                    # 否则 idle 永远被刷回 0，model_idle_max/tool_max 分层致命上限
                    # 成为死代码，只有 absolute_max(900s) 兜底触发 —— 见 09-15 根因
                    # 排查：stalled 轮 idle=0s，但 agent 实际卡在「等模型首 token」。
                    # 心跳只负责 keep-alive 与 stall notice；真实活动由下方真实事件
                    # 分支 mark_activity() 负责，使 300s/600s 分层上限真正生效。
                    if watchdog.should_notice():
                        logger.warning(
                            "stream stall notice: idle=%.0fs tool_active=%s",
                            watchdog.state.idle, watchdog.state.tool_active,
                        )
                    if watchdog.is_fatal():
                        logger.error(
                            "stream watchdog fatal: elapsed=%.0fs idle=%.0fs tool_active=%s",
                            watchdog.state.elapsed, watchdog.state.idle,
                            watchdog.state.tool_active,
                        )
                        raise TimeoutError(
                            "生成超时：本轮推理或工具调用耗时过长，已被安全机制中断。"
                            "建议简化任务、开启历史压缩（输入 /compact）或稍后重试。"
                        )
                    async for obj in self._envelope.heartbeat():
                        yield obj
                    continue

                # 真实事件：刷新活动，按工具/模型切换致命上限。
                event_count += 1
                watchdog.mark_activity()
                if self._is_tool_event(event):
                    watchdog.set_tool_active(True)
                    # AEGIS 自进化钩子：从工具事件中提取名称和结果
                    self._maybe_feed_evolution(event)
                else:
                    watchdog.set_tool_active(False)

                # 总安全网（absolute_max）必须在真实事件路径上也生效：持续吐
                # token 的流事件间隔 < HEARTBEAT_INTERVAL_SECONDS(25s)，心跳 tick
                # 永不触发，若只在 heartbeat 分支检查，则 elapsed>=absolute_max
                # 永远无法中断（见 09-16 根因：is_fatal 调用点被心跳分支独占）。
                # mark_activity() 刚刷新 idle≈0，故本路径真正生效的是
                # elapsed>=absolute_max（model_idle_max/tool_max 按设计不该在
                # 活跃流上触发，避免误伤等待中的正常流）。
                #
                # 性能：真实事件可能是逐 token 高频事件，用「每
                # _WATCHDOG_CHECK_EVERY_N_EVENTS 个事件」或「距上次检查超过
                # _WATCHDOG_CHECK_MAX_INTERVAL_SECONDS 秒」双阈值节流
                # is_fatal()，判定精度最坏被推迟 0.5s。
                now = time.monotonic()
                if (
                    event_count % _WATCHDOG_CHECK_EVERY_N_EVENTS == 0
                    or (now - last_fatal_check)
                    >= _WATCHDOG_CHECK_MAX_INTERVAL_SECONDS
                ):
                    last_fatal_check = now
                    if watchdog.is_fatal():
                        logger.error(
                            "stream watchdog fatal(event path): "
                            "elapsed=%.0fs idle=%.0fs tool_active=%s",
                            watchdog.state.elapsed,
                            watchdog.state.idle,
                            watchdog.state.tool_active,
                        )
                        raise TimeoutError(
                            "生成超时：本轮推理或工具调用耗时过长，已被安全机制中断。"
                            "建议简化任务、开启历史压缩（输入 /compact）或稍后重试。"
                        )

                async for obj in self._envelope.translate_event(event):
                    yield obj
        finally:
            # 释放算力配额 + 产出可持续度量（无论成功/异常都打点）。
            await scheduler.release(self._task_id)
            est = self._sus.stop(token_estimate=getattr(self._agent, "last_token_count", 0) or 0)
            # 把可持续度量写入进程内环形缓冲，供 dashboard 聚合采集。
            from ..governance.sustainability import record

            record(est)

    def _maybe_feed_evolution(self, event: Any) -> None:
        """从工具事件中提取信息并注入自进化引擎（no_raise）。"""
        if self._evo_engine is None:
            return
        try:
            # 尝试从事件中提取工具名和结果
            event_name = type(event).__name__.lower()
            tool_name = ""
            success = True
            error = ""

            # 尝试多种事件属性
            if hasattr(event, "tool_name"):
                tool_name = event.tool_name or ""
            elif hasattr(event, "name"):
                tool_name = str(event.name or "")

            if hasattr(event, "result"):
                result = event.result
                if isinstance(result, str) and ("error" in result.lower() or "exception" in result.lower()):
                    success = False
                    error = result[:500]
            elif hasattr(event, "error"):
                success = False
                error = str(event.error)[:500]
            elif "error" in event_name or "fail" in event_name:
                success = False
                error = event_name

            if tool_name:
                self._turn_id_counter += 1
                self._evo_engine.on_tool_result(
                    tool_name=tool_name,
                    success=success,
                    error=error,
                    session_id=self._session_id or self._task_id,
                    turn_id=f"{self._task_id}_t{self._turn_id_counter}",
                )
        except Exception:
            pass  # no_raise


__all__ = ["AgentExecutor"]
