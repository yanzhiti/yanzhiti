# -*- coding: utf-8 -*-
"""Background camera watcher — physical-world change detection.

System 1 loop: cheap local frame diffing every *interval* seconds; when
the scene changes beyond *sensitivity* (and outside *cooldown*), the
frame is archived and (optionally) described by the VLM, then appended
to scene memory as an ``event`` record.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import numpy as np

from . import scene_memory
from .describe import describe_image
from .perception import capture_frame, diff_score, save_frame_jpeg, to_diff_key

logger = logging.getLogger(__name__)

__all__ = ["WatchConfig", "EmbodimentWatcher", "get_watcher"]


@dataclass
class WatchConfig:
    """Watcher tuning."""

    interval: float = 10.0
    sensitivity: float = 10.0
    cooldown: float = 60.0
    describe: bool = False
    notify: bool = False
    camera_index: int = 0


@dataclass
class _Stats:
    started_at: float = 0.0
    ticks: int = 0
    events: int = 0
    last_event: Optional[Dict[str, Any]] = None
    last_error: str = ""


class EmbodimentWatcher:
    """Singleton asyncio watch loop with injectable capture for tests."""

    _instance: Optional["EmbodimentWatcher"] = None

    @classmethod
    def get_instance(cls) -> "EmbodimentWatcher":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._config: WatchConfig = WatchConfig()
        self._stats = _Stats()
        self._last_key: Optional[np.ndarray] = None
        self._last_event_ts = 0.0
        # Loop-independent liveness flag: a task bound to a dead event
        # loop never reports done(), so don't rely on _task alone.
        self._running = False
        # Test seams
        self.capture_fn = capture_frame
        self.describe_fn = describe_image

    # ── lifecycle ───────────────────────────────────────────────────────
    def start(self, config: WatchConfig) -> Dict[str, Any]:
        if self._running:
            raise RuntimeError("Watcher is already running")
        self._config = config
        self._stats = _Stats(started_at=time.time())
        self._last_key = None
        self._last_event_ts = 0.0
        self._stop_event = asyncio.Event()
        self._running = True
        self._task = asyncio.get_running_loop().create_task(self._loop())
        logger.info(
            "Embodiment watcher started: interval=%ss sensitivity=%s",
            config.interval,
            config.sensitivity,
        )
        return self.status()

    def stop(self) -> Dict[str, Any]:
        if self._stop_event:
            self._stop_event.set()
        if self._task:
            self._task.cancel()
        self._task = None
        self._running = False
        return self.status()

    def status(self) -> Dict[str, Any]:
        return {
            "running": self._running,
            "config": {
                "interval": self._config.interval,
                "sensitivity": self._config.sensitivity,
                "cooldown": self._config.cooldown,
                "describe": self._config.describe,
                "notify": self._config.notify,
                "camera_index": self._config.camera_index,
            },
            "started_at": self._stats.started_at,
            "ticks": self._stats.ticks,
            "events": self._stats.events,
            "last_event": self._stats.last_event,
            "last_error": self._stats.last_error,
        }

    # ── detection core (pure, unit-testable) ────────────────────────────
    def detect_change(
        self,
        prev_key: Optional[np.ndarray],
        frame: np.ndarray,
        config: WatchConfig,
        now: float,
    ) -> Tuple[bool, float, np.ndarray]:
        """Compare one frame against *prev_key*.

        Returns ``(changed, score, new_key)``. ``changed`` requires the
        score to clear ``sensitivity`` and the cooldown to have elapsed.
        """
        key = to_diff_key(frame)
        if prev_key is None:
            return False, 0.0, key
        score = diff_score(prev_key, key)
        if score < config.sensitivity:
            return False, score, key
        if now - self._last_event_ts < config.cooldown:
            return False, score, key
        return True, score, key

    def emit_event(
        self,
        frame: np.ndarray,
        score: float,
        config: WatchConfig,
        now: float,
    ) -> Dict[str, Any]:
        """Archive the frame and append an event record (sync, fast)."""
        self._last_event_ts = now
        name = f"event_{int(now * 1000)}.jpg"
        path = scene_memory.frames_dir() / name
        saved = save_frame_jpeg(frame, str(path))
        return scene_memory.append_record(
            kind="event",
            image=str(path) if saved else "",
            diff=score,
            camera_index=config.camera_index,
            ts=now,
        )

    # ── loop ────────────────────────────────────────────────────────────
    async def _loop(self) -> None:
        stop_event = self._stop_event
        assert stop_event is not None
        while not stop_event.is_set():
            try:
                cfg = self._config
                frame = await asyncio.to_thread(
                    self.capture_fn,
                    cfg.camera_index,
                )
                if frame is None:
                    self._stats.last_error = "camera unavailable"
                else:
                    self._stats.last_error = ""
                    self._stats.ticks += 1
                    now = time.time()
                    changed, score, key = self.detect_change(
                        self._last_key,
                        frame,
                        cfg,
                        now,
                    )
                    self._last_key = key
                    if changed:
                        record = self.emit_event(frame, score, cfg, now)
                        self._stats.events += 1
                        self._stats.last_event = record
                        # ---- optional notifications ----
                        if cfg.notify:
                            # Persist to inbox (Console Inbox page,
                            # picked up by its 6s polling loop)
                            try:
                                from yanzhiti.app.inbox_store import (
                                    append_event as _append_inbox,
                                )

                                await _append_inbox(
                                    agent_id=None,
                                    source_type="camera",
                                    source_id=f"camera:{cfg.camera_index}",
                                    event_type="camera_change",
                                    status="success",
                                    severity="info",
                                    title="摄像头检测到画面变化",
                                    body=record.get(
                                        "description", f"变化分数 {score:.1f}"
                                    )
                                    or "检测到画面变化",
                                    payload={
                                        "diff": record.get("diff"),
                                        "image": record.get("image"),
                                        "ts": record.get("ts"),
                                    },
                                )
                            except Exception:  # noqa: BLE001 - keep loop alive
                                pass
                        if cfg.describe and record.get("image"):
                            try:
                                desc = await self.describe_fn(record["image"])
                                record["description"] = desc
                                scene_memory.update_record(
                                    record["ts"],
                                    description=desc,
                                )
                            except Exception as e:  # noqa: BLE001
                                logger.debug("describe failed: %s", e)
            except asyncio.CancelledError:
                self._running = False
                raise
            except Exception as e:  # noqa: BLE001 - keep the loop alive
                self._stats.last_error = str(e)
                logger.warning("watcher tick failed: %s", e)
            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=self._config.interval,
                )
                break
            except asyncio.TimeoutError:
                continue


def get_watcher() -> EmbodimentWatcher:
    return EmbodimentWatcher.get_instance()
