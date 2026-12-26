# -*- coding: utf-8 -*-
"""分层流式看门狗 —— 加固 XINGZIERAI51 process_message_stream 思路到 YanZhiTi。

YanZhiTi 已有 ``runtime/heartbeat.py``（异步流空闲心跳 + asyncio.shield 防取消）
与 ``executor.py`` 的 ``AgentExecutor``。本模块在心跳之上追加**分层致命超时**
与**逐 token 停滞检测**，对齐 XINGZIERAI51 的四层看门狗：

* tool_active=True  → STREAM_TOOL_MAX_SECONDS（默认 600，外部流程卡死）
* tool_active=False → STREAM_MODEL_IDLE_MAX_SECONDS（默认 300，模型无响应）
* 总安全网 STREAM_ABSOLUTE_MAX_SECONDS（默认 900，仅兜底）
* 未达致命上限时，每 STREAM_STALL_TIMEOUT_SECONDS（默认 180）发一次 notice 不刷屏

用法：在 ``AgentExecutor.run`` 的循环里用本看门狗包裹，得到 (elapsed, stalled)
信号，由 executor 决定发心跳/notice 还是中断。
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from typing import Optional


def _env_float(name: str, default: float) -> float:
    """读取浮点环境变量，非法值回退默认值。"""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


@dataclass
class WatchdogConfig:
    stall_timeout: float = 180.0       # 未达致命上限时的 notice 周期
    model_idle_max: float = 600.0      # 模型无响应致命上限（10min，本地慢模型推理可达数分钟）
    tool_max: float = 1800.0           # 工具/外部流程卡死致命上限（30min）
    pure_text_max: float = 3600.0      # 连续纯文本生成致命上限（60min，本地慢模型+长文本）
    absolute_max: float = 7200.0       # 总安全网（120min，极慢本地模型完整任务兜底）

    @classmethod
    def from_env(cls) -> "WatchdogConfig":
        """从环境变量覆盖默认值，支持运维热调参（重启生效）。"""
        return cls(
            stall_timeout=_env_float("YZT_WATCHDOG_STALL_SECONDS", cls.stall_timeout),
            model_idle_max=_env_float("YZT_WATCHDOG_MODEL_IDLE_SECONDS", cls.model_idle_max),
            tool_max=_env_float("YZT_WATCHDOG_TOOL_MAX_SECONDS", cls.tool_max),
            pure_text_max=_env_float("YZT_WATCHDOG_PURE_TEXT_SECONDS", cls.pure_text_max),
            absolute_max=_env_float("YZT_WATCHDOG_ABSOLUTE_SECONDS", cls.absolute_max),
        )


@dataclass
class WatchdogState:
    start: float
    last_activity: float
    last_notice: float
    tool_active: bool = False
    last_tool: float = 0.0  # 上次工具调用的时刻（无工具时为 start）

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.start

    @property
    def idle(self) -> float:
        return time.monotonic() - self.last_activity


class StreamWatchdog:
    """跟踪流式活动，给出致命超时判定与 notice 时机。"""

    def __init__(self, cfg: Optional[WatchdogConfig] = None) -> None:
        self.cfg = cfg or WatchdogConfig()
        now = time.monotonic()
        self._state = WatchdogState(
            start=now, last_activity=now, last_notice=now, last_tool=now
        )

    def mark_activity(self) -> None:
        """真实 chunk 到达时刷新 last_activity。"""
        self._state.last_activity = time.monotonic()

    def set_tool_active(self, active: bool) -> None:
        self._state.tool_active = active
        if active:
            self._state.last_tool = time.monotonic()

    def fatal_cap(self) -> float:
        """当前致命上限（按 tool_active 选择）。"""
        return self.cfg.tool_max if self._state.tool_active else self.cfg.model_idle_max

    def is_fatal(self) -> bool:
        """是否超过致命上限或总安全网。

        三层判定：
        * 总安全网 absolute_max；
        * 空闲/工具卡死（idle >= fatal_cap）；
        * 连续纯文本生成（无工具调用）超过 pure_text_max —— 覆盖模型持续吐
          相似文本（idle≈0）的死循环：它既不触发 idle，也因无工具调用而绕开
          tool_max，只有 absolute_max 兜底，过去会拖满 900s（见 09-16 根因：
          假新闻列表 1..900 数字暴涨的退化输出）。
        """
        s = self._state
        no_tool_elapsed = time.monotonic() - s.last_tool
        return (
            s.elapsed >= self.cfg.absolute_max
            or s.idle >= self.fatal_cap()
            or (not s.tool_active and no_tool_elapsed >= self.cfg.pure_text_max)
        )

    def should_notice(self) -> bool:
        """是否该发一次非致命 stall notice（且未到致命上限）。"""
        if self.is_fatal():
            return False
        now = time.monotonic()
        if now - self._state.last_notice >= self.cfg.stall_timeout:
            self._state.last_notice = now
            return True
        return False

    @property
    def state(self) -> WatchdogState:
        return self._state


__all__ = ["WatchdogConfig", "WatchdogState", "StreamWatchdog"]
