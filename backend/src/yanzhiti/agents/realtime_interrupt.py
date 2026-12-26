# -*- coding: utf-8 -*-
"""RealtimeAgent 语音打断 —— 对标 OpenAI RealtimeAgent（§4-3 延伸项）。

OpenAI RealtimeAgent 支持「语音打断」：用户在 agent 说话过程中插话，agent 立即
中断当前输出并响应新输入。本模块提供后端的「打断仲裁」原语：

* ``RealtimeSession`` 跟踪某个实时会话的当前状态（speaking / listening）。
* ``interrupt(session_id)`` 标记打断：把状态切回 listening，并登记一个
  interruption 事件供调用方中止当前生成。
* 默认关闭（仅当 ``YANZHITI_REALTIME_INTERRUPT_ENABLED`` 开启时参与仲裁）。

真正的语音捕获/WS 传输在前端与基础设施层（Tauri + WS），后端只负责状态仲裁
与向生成循环发出「应中断」信号，避免在主链路引入音频依赖。
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List

from ..constant import EnvVarLoader

_ENABLED_ENV = "YANZHITI_REALTIME_INTERRUPT_ENABLED"


class RealtimeState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    SPEAKING = "speaking"


@dataclass
class RealtimeSession:
    session_id: str
    state: RealtimeState = RealtimeState.IDLE
    last_interrupt_at: float = 0.0
    interruptions: List[float] = field(default_factory=list)


class RealtimeInterruptionHandler:
    """进程级实时打断仲裁器。"""

    def __init__(self) -> None:
        self._sessions: Dict[str, RealtimeSession] = {}
        self._lock = threading.Lock()

    @staticmethod
    def is_enabled() -> bool:
        return EnvVarLoader.get_bool(_ENABLED_ENV, False)

    def _get(self, session_id: str) -> RealtimeSession:
        sess = self._sessions.get(session_id)
        if sess is None:
            sess = RealtimeSession(session_id=session_id, state=RealtimeState.LISTENING)
            self._sessions[session_id] = sess
        return sess

    def mark_speaking(self, session_id: str) -> None:
        with self._lock:
            self._get(session_id).state = RealtimeState.SPEAKING

    def mark_listening(self, session_id: str) -> None:
        with self._lock:
            self._get(session_id).state = RealtimeState.LISTENING

    def interrupt(self, session_id: str) -> bool:
        """标记一次打断：把状态切回 listening 并登记事件。

        Returns:
            是否真的发生了状态切换（speaking -> listening）。调用方可据此
            决定是否中止当前生成。
        """
        with self._lock:
            sess = self._get(session_id)
            if sess.state is not RealtimeState.SPEAKING:
                return False
            sess.state = RealtimeState.LISTENING
            sess.last_interrupt_at = time.time()
            sess.interruptions.append(sess.last_interrupt_at)
        return True

    def should_abort(self, session_id: str, since_token: float) -> bool:
        """生成循环轮询：若 ``since_token`` 之后发生过打断则返回 True。"""
        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                return False
            return sess.last_interrupt_at > since_token

    def state(self, session_id: str) -> RealtimeState:
        with self._lock:
            return self._get(session_id).state


# 进程级单例
_global = RealtimeInterruptionHandler()


def get_handler() -> RealtimeInterruptionHandler:
    return _global


__all__ = [
    "RealtimeInterruptionHandler",
    "RealtimeSession",
    "RealtimeState",
    "get_handler",
]
