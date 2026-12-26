# -*- coding: utf-8 -*-
"""WebSocket reconnection manager with exponential backoff."""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


class DisconnectReason(str, Enum):
    """Reason for disconnection."""
    NORMAL = "normal"
    NETWORK_ERROR = "network_error"
    TIMEOUT = "timeout"
    SERVER_CLOSE = "server_close"
    PROTOCOL_ERROR = "protocol_error"
    UNKNOWN = "unknown"


class ReconnectionState(str, Enum):
    """Reconnection state."""
    IDLE = "idle"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    RECONNECTING = "reconnecting"
    FAILED = "failed"
    BACKING_OFF = "backing_off"


@dataclass
class ReconnectionAttempt:
    """Record of a reconnection attempt."""
    attempt_number: int
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    success: bool = False
    error: Optional[str] = None
    delay_used: float = 0.0


class ExponentialBackoff:
    """Exponential backoff with jitter for reconnection."""
    
    def __init__(
        self,
        initial: float = 1.0,
        max_delay: float = 30.0,
        multiplier: float = 2.0,
        jitter: bool = True,
    ):
        self.initial = initial
        self.max_delay = max_delay
        self.multiplier = multiplier
        self.jitter = jitter
        self._current_delay = initial
        self._attempts = 0
    
    def get_delay(self, attempt: int) -> float:
        """Calculate delay for given attempt number with optional jitter."""
        delay = min(self.initial * (self.multiplier ** attempt), self.max_delay)
        
        if self.jitter:
            delay = delay * (0.5 + random.random())
        
        return max(delay, 0.1)
    
    def reset(self):
        """Reset backoff state."""
        self._current_delay = self.initial
        self._attempts = 0
    
    def record_success(self):
        """Record successful connection."""
        self.reset()
    
    def record_failure(self):
        """Record failed connection attempt."""
        self._attempts += 1


class ReconnectionManager:
    """
    WebSocket reconnection manager.
    
    Features:
    - Exponential backoff with jitter
    - Maximum retry limit
    - Unconfirmed message queue
    - Connection state tracking
    - Automatic fallback to file system on persistent failure
    """
    
    def __init__(
        self,
        config: Any,
        ws_channel: Any,
        fs_channel: Optional[Any] = None,
        on_reconnecting: Optional[Callable[[int], None]] = None,
        on_reconnected: Optional[Callable[[], None]] = None,
        on_failed: Optional[Callable[[], None]] = None,
        on_fallback: Optional[Callable[[], None]] = None,
    ):
        self.config = config
        self.ws_channel = ws_channel
        self.fs_channel = fs_channel
        
        self._on_reconnecting = on_reconnecting
        self._on_reconnected = on_reconnected
        self._on_failed = on_failed
        self._on_fallback = on_fallback
        
        self._state = ReconnectionState.IDLE
        self._backoff = ExponentialBackoff(
            initial=config.initial_delay,
            max_delay=config.max_delay,
            multiplier=config.multiplier,
            jitter=config.jitter,
        )
        self._max_retries = config.max_retries
        
        self._unconfirmed_messages: Dict[str, Any] = {}
        self._attempt_history: List[ReconnectionAttempt] = []
        self._disconnect_reason: Optional[DisconnectReason] = None
        self._last_disconnect_time: Optional[str] = None
        
        self._running = False
        self._reconnect_task: Optional[asyncio.Task] = None
    
    @property
    def state(self) -> ReconnectionState:
        return self._state
    
    @property
    def unconfirmed_count(self) -> int:
        return len(self._unconfirmed_messages)
    
    async def handle_disconnect(self, reason: DisconnectReason):
        """Handle a disconnection event and initiate reconnection if needed."""
        logger.warning(f"WebSocket disconnected: {reason.value}")
        
        self._disconnect_reason = reason
        self._last_disconnect_time = datetime.now(timezone.utc).isoformat()
        self._update_state(ReconnectionState.DISCONNECTED)
        
        if reason == DisconnectReason.NORMAL:
            logger.info("Normal disconnect, no reconnection needed")
            self._backoff.reset()
            return
        
        await self.start_reconnection()
    
    async def start_reconnection(self):
        """Start the reconnection process."""
        if self._state == ReconnectionState.RECONNECTING:
            logger.warning("Already reconnecting")
            return
        
        self._update_state(ReconnectionState.RECONNECTING)
        self._running = True
        
        self._reconnect_task = asyncio.create_task(self._reconnect_loop())
    
    async def stop_reconnection(self):
        """Stop any ongoing reconnection attempts."""
        self._running = False
        
        if self._reconnect_task:
            self._reconnect_task.cancel()
            try:
                await self._reconnect_task
            except asyncio.CancelledError:
                pass
    
    async def _reconnect_loop(self):
        retry_count = 0
        
        while self._running and retry_count < self._max_retries:
            try:
                delay = self._backoff.get_delay(retry_count)
                
                self._update_state(ReconnectionState.BACKING_OFF)
                
                if self._on_reconnecting:
                    self._on_reconnecting(retry_count + 1)
                
                logger.info(
                    f"Reconnecting in {delay:.1f}s... "
                    f"(attempt {retry_count + 1}/{self._max_retries})"
                )
                
                await asyncio.sleep(delay)
                
                attempt = ReconnectionAttempt(
                    attempt_number=retry_count + 1,
                    delay_used=delay,
                )
                
                try:
                    connected = await self.ws_channel.connect()
                    
                    if connected:
                        attempt.success = True
                        self._attempt_history.append(attempt)
                        
                        await self._retransmit_unconfirmed()
                        
                        self._backoff.record_success()
                        self._update_state(ReconnectionState.CONNECTED)
                        self._running = False
                        
                        logger.info(f"Reconnection successful after {retry_count + 1} attempts")
                        
                        if self._on_reconnected:
                            self._on_reconnected()
                        
                        return
                    
                    else:
                        attempt.error = "Connection returned False"
                        
                except Exception as e:
                    attempt.error = str(e)
                    logger.error(f"Reconnection attempt failed: {e}")
                
                self._attempt_history.append(attempt)
                self._backoff.record_failure()
                retry_count += 1
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Reconnection loop error: {e}")
                retry_count += 1
        
        if retry_count >= self._max_retries:
            logger.error(f"Max reconnection attempts ({self._max_retries}) reached")
            
            self._update_state(ReconnectionState.FAILED)
            self._running = False
            
            if self._on_failed:
                self._on_failed()
            
            await self._fallback_to_filesystem()
    
    async def _retransmit_unconfirmed(self):
        """Retransmit messages that were not confirmed before disconnect."""
        if not self._unconfirmed_messages:
            return
        
        logger.info(f"Retransmitting {len(self._unconfirmed_messages)} unconfirmed messages")
        
        for msg_id, message in list(self._unconfirmed_messages.items()):
            try:
                sent = await self.ws_channel.send(message)
                
                if sent:
                    del self._unconfirmed_messages[msg_id]
                    logger.debug(f"Retransmitted message {msg_id}")
                else:
                    logger.warning(f"Failed to retransmit message {msg_id}")
                    
            except Exception as e:
                logger.error(f"Error retransmitting message {msg_id}: {e}")
    
    async def _fallback_to_file_system(self):
        """Fall back to file system channel when WebSocket fails permanently."""
        logger.warning("Falling back to file system channel")
        
        if self.fs_channel and await self.fs_channel.is_available():
            for msg_id, message in list(self._unconfirmed_messages.items()):
                try:
                    sent = await self.fs_channel.send(message)
                    
                    if sent:
                        del self._unconfirmed_messages[msg_id]
                        logger.info(f"Fallback: Sent message {msg_id} to filesystem")
                        
                except Exception as e:
                    logger.error(f"Fallback send failed for {msg_id}: {e}")
        
        if self._on_fallback:
            self._on_fallback()
    
    def add_unconfirmed_message(self, message_id: str, message: Any):
        """Add a message to the unconfirmed queue."""
        self._unconfirmed_messages[message_id] = message
    
    def confirm_message(self, message_id: str):
        """Remove a message from the unconfirmed queue (was acknowledged)."""
        if message_id in self._unconfirmed_messages:
            del self._unconfirmed_messages[message_id]
    
    def clear_unconfirmed(self):
        """Clear all unconfirmed messages."""
        count = len(self._unconfirmed_messages)
        self._unconfirmed_messages.clear()
        logger.info(f"Cleared {count} unconfirmed messages")
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get reconnection statistics."""
        successful_attempts = sum(1 for a in self._attempt_history if a.success)
        failed_attempts = sum(1 for a in self._attempt_history if not a.success)
        
        return {
            "state": self._state.value,
            "disconnect_reason": self._disconnect_reason.value if self._disconnect_reason else None,
            "last_disconnect_time": self._last_disconnect_time,
            "total_attempts": len(self._attempt_history),
            "successful_attempts": successful_attempts,
            "failed_attempts": failed_attempts,
            "unconfirmed_messages": len(self._unconfirmed_messages),
            "current_backoff_delay": self._backoff.get_delay(self._backoff._attempts),
        }
    
    def _update_state(self, new_state: ReconnectionState):
        old_state = self._state
        self._state = new_state
        
        if old_state != new_state:
            logger.debug(f"Reconnection state: {old_state.value} -> {new_state.value}")
