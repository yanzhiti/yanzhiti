# -*- coding: utf-8 -*-
"""Heartbeat management for CODE Bridge."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class HeartbeatStatus:
    """Current heartbeat status."""
    is_running: bool = False
    last_heartbeat: Optional[str] = None
    missed_beats: int = 0
    total_beats_sent: int = 0
    total_beats_received: int = 0
    interval_seconds: float = 10.0
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_running": self.is_running,
            "last_heartbeat": self.last_heartbeat,
            "missed_beats": self.missed_beats,
            "total_beats_sent": self.total_beats_sent,
            "total_beats_received": self.total_beats_received,
            "interval_seconds": self.interval_seconds,
        }


class HeartbeatManager:
    """
    Heartbeat manager for monitoring connection health.
    
    Features:
    - Periodic heartbeat sending
    - Missed beat detection
    - Automatic status reporting
    - Configurable intervals and thresholds
    """
    
    def __init__(
        self,
        config: Any,
        bridge: Any,
        on_missed_beat: Optional[Callable[[int], None]] = None,
        on_connection_lost: Optional[Callable[[], None]] = None,
        on_status_update: Optional[Callable[[HeartbeatStatus], None]] = None,
    ):
        self.config = config
        self.bridge = bridge
        
        self._on_missed_beat = on_missed_beat
        self._on_connection_lost = on_connection_lost
        self._on_status_update = on_status_update
        
        self._status = HeartbeatStatus()
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._shutdown_event = asyncio.Event()
        
        self._max_missed_beats = getattr(config, 'ping_interval', 30) // 10 or 3
        self._interval = getattr(config, 'ping_interval', 30)
        self._status.interval_seconds = self._interval
    
    @property
    def status(self) -> HeartbeatStatus:
        return self._status
    
    async def start(self):
        """Start the heartbeat loop."""
        if self._running:
            logger.warning("Heartbeat already running")
            return
        
        logger.info(f"Starting heartbeat (interval: {self._interval}s)")
        self._running = True
        self._status.is_running = True
        
        self._task = asyncio.create_task(self._heartbeat_loop())
    
    async def stop(self):
        """Stop the heartbeat loop."""
        if not self._running:
            return
        
        logger.info("Stopping heartbeat")
        self._running = False
        self._shutdown_event.set()
        self._status.is_running = False
        
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
    
    async def send_heartbeat(self) -> bool:
        """Send a single heartbeat immediately."""
        try:
            from ..messages import HeartbeatMessage
            
            heartbeat = HeartbeatMessage(
                daemon_status="alive",
                uptime_seconds=self.bridge.status.uptime_seconds if hasattr(self.bridge, 'status') else 0.0,
                active_tasks=[],
            )
            
            sent = await self.bridge.send(heartbeat)
            
            if sent:
                self._status.last_heartbeat = datetime.now(timezone.utc).isoformat()
                self._status.total_beats_sent += 1
                self._status.missed_beats = 0
            
            return sent
            
        except Exception as e:
            logger.error(f"Failed to send heartbeat: {e}")
            return False
    
    async def _heartbeat_loop(self):
        background_task = asyncio.create_task(self._background_loop())
        try:
            await background_task
        except asyncio.CancelledError:
            pass
    
    async def _background_loop(self):
        while self._running and not self._shutdown_event.is_set():
            try:
                sent = await self.send_heartbeat()
                
                if not sent:
                    self._status.missed_beats += 1
                    
                    if self._on_missed_beat:
                        self._on_missed_beat(self._status.missed_beats)
                    
                    if self._status.missed_beats >= self._max_missed_beats:
                        logger.error(
                            f"Too many missed beats ({self._status.missed_beats})"
                        )
                        
                        if self._on_connection_lost:
                            self._on_connection_lost()
                        
                        break
                
                if self._on_status_update:
                    self._on_status_update(self._status)
                
                await asyncio.wait_for(
                    self._shutdown_event.wait(),
                    timeout=self._interval
                )
                
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Heartbeat loop error: {e}")
                await asyncio.sleep(5)
    
    def record_received_heartbeat(self):
        """Record that a heartbeat was received."""
        self._status.total_beats_received += 1
        self._status.missed_beats = 0
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get heartbeat statistics."""
        base_stats = self._status.to_dict()
        
        base_stats["max_missed_beats"] = self._max_missed_beats
        base_stats["health"] = (
            "healthy" if self._status.missed_beats == 0
            else "degraded" if self._status.missed_beats < self._max_missed_beats
            else "unhealthy"
        )
        
        return base_stats
