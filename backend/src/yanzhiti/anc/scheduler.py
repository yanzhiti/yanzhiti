# -*- coding: utf-8 -*-
"""ANC 后台同步调度器。

一个守护线程，周期性跑 :meth:`ANCClient.sync_once`。选线程而非 asyncio task，
是为了让同步彻底独立于事件循环——即便主应用的 loop 被长任务阻塞，
同步也照常进行，反之同步卡住也影响不到主流程。

启停都是幂等的，重复调用安全。
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from .client import ANCClient, get_anc_client

logger = logging.getLogger(__name__)


class ANCScheduler:
    """周期性同步的守护线程。"""

    def __init__(self, client: Optional[ANCClient] = None) -> None:
        self._client = client or get_anc_client()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._runs = 0
        self._last_error = ""
        self._started_at = ""

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """启动后台同步。返回是否真正启动。"""
        with self._lock:
            if self.running:
                return True
            cfg = self._client.config
            if not cfg.enabled or not cfg.auto_sync:
                logger.debug("anc: scheduler not started (disabled)")
                return False

            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="anc-sync", daemon=True
            )
            self._thread.start()
            self._started_at = datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            )
            logger.info(
                "anc: scheduler started interval=%ss",
                cfg.sync_interval_seconds,
            )
            return True

    def stop(self, timeout: float = 5.0) -> None:
        """请求停止并等待线程退出。"""
        with self._lock:
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            logger.info("anc: scheduler stopped")

    def trigger(self, genome: Any = None) -> dict[str, Any]:
        """立即跑一次同步（不影响周期节奏）。"""
        return self._client.sync_once(genome=genome)

    def _loop(self) -> None:
        interval = max(5.0, float(self._client.config.sync_interval_seconds))
        # 启动后先等一个短间隔再首同步，避免和应用启动争抢资源。
        if self._stop.wait(min(15.0, interval)):
            return
        while not self._stop.is_set():
            try:
                report = self._client.sync_once()
                self._runs += 1
                if not report.get("ok"):
                    self._last_error = str(report.get("error", ""))
                    logger.debug("anc: sync reported %s", self._last_error)
                else:
                    self._last_error = ""
            except Exception as exc:  # noqa: BLE001 - 守护线程绝不能死
                self._last_error = str(exc)
                logger.exception("anc: scheduler iteration failed")
            # 配置可能被热改，每轮重新读取间隔
            interval = max(5.0, float(self._client.config.sync_interval_seconds))
            if self._stop.wait(interval):
                break

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "runs": self._runs,
            "last_error": self._last_error,
            "started_at": self._started_at,
            "interval_seconds": self._client.config.sync_interval_seconds,
        }


_scheduler: Optional[ANCScheduler] = None
_scheduler_lock = threading.Lock()


def get_scheduler() -> ANCScheduler:
    """返回进程级调度器单例。"""
    global _scheduler
    if _scheduler is None:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = ANCScheduler()
    return _scheduler


def start_anc_sync() -> bool:
    """应用启动钩子。配置未开启时静默跳过。"""
    try:
        return get_scheduler().start()
    except Exception:  # noqa: BLE001 - 启动 ANC 失败不能阻断应用启动
        logger.exception("anc: failed to start scheduler")
        return False


def stop_anc_sync() -> None:
    """应用关闭钩子。"""
    try:
        if _scheduler is not None:
            _scheduler.stop()
    except Exception:  # noqa: BLE001
        logger.exception("anc: failed to stop scheduler")
