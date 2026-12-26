# -*- coding: utf-8 -*-
"""Main CODE Bridge implementation."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .config import BridgeConfig
from .messages import (
    BridgeMessage,
    MessageType,
    TaskRequestMessage,
    TaskResponseMessage,
    HeartbeatMessage,
    ErrorMessage,
    create_message_id,
)
from .channels import (
    BaseChannel,
    ChannelType,
    ChannelStatus,
    WebSocketChannel,
    FileSystemChannel,
    HTTPChannel,
)

logger = logging.getLogger(__name__)


class ConnectionState(str, Enum):
    """Overall bridge connection state."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DEGRADED = "degraded"  # Running but with limited functionality
    RECONNECTING = "reconnecting"
    ERROR = "error"


@dataclass
class BridgeStatus:
    """Current status of the bridge."""
    state: ConnectionState = ConnectionState.DISCONNECTED
    active_channels: List[str] = field(default_factory=list)
    tasks_sent: int = 0
    tasks_received: int = 0
    tasks_completed: int = 0
    tasks_failed: int = 0
    last_activity: Optional[str] = None
    uptime_seconds: float = 0.0
    errors_count: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state.value,
            "active_channels": self.active_channels,
            "tasks_sent": self.tasks_sent,
            "tasks_received": self.tasks_received,
            "tasks_completed": self.tasks_completed,
            "tasks_failed": self.tasks_failed,
            "last_activity": self.last_activity,
            "uptime_seconds": round(self.uptime_seconds, 2),
            "errors_count": self.errors_count,
        }


class CODEBridge:
    """Main bidirectional communication bridge between src.yanzhiti.agents.xingzierai_port and Codex CLI.
    
    Features:
    - Multi-channel support (WebSocket + FileSystem + HTTP)
    - Automatic channel failover
    - Message routing and delivery confirmation
    - Status monitoring and health checks
    - Graceful shutdown handling
    """
    
    def __init__(
        self,
        config: Optional[BridgeConfig] = None,
        on_task_complete: Optional[Callable[[TaskResponseMessage], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
        on_status_change: Optional[Callable[[ConnectionState], None]] = None,
    ):
        self.config = config or BridgeConfig()
        self._status = BridgeStatus()
        self._state = ConnectionState.DISCONNECTED
        
        self._on_task_complete = on_task_complete
        self._on_error = on_error
        self._on_status_change = on_status_change
        
        self._ws_channel: Optional[WebSocketChannel] = None
        self._fs_channel: Optional[FileSystemChannel] = None
        self._http_channel: Optional[HTTPChannel] = None
        
        self._active_channel: Optional[BaseChannel] = None
        self._pending_messages: Dict[str, BridgeMessage] = {}
        
        self._running = False
        self._start_time: Optional[float] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._shutdown_event = asyncio.Event()
        
        self._ensure_directories()
    
    @property
    def status(self) -> BridgeStatus:
        return self._status
    
    @property
    def state(self) -> ConnectionState:
        return self._state
    
    @property
    def is_connected(self) -> bool:
        return self._state in (ConnectionState.CONNECTED, ConnectionState.DEGRADED)
    
    async def start(self) -> bool:
        """Start the bridge and connect to all channels."""
        if self._running:
            logger.warning("Bridge already running")
            return True
        
        logger.info("Starting CODE Bridge...")
        self._update_state(ConnectionState.CONNECTING)
        self._start_time = time.time()
        self._running = True
        
        try:
            channels_started = []
            
            if self.config.ws.enabled:
                self._ws_channel = WebSocketChannel(
                    config=self.config.ws,
                    on_message_callback=self._handle_incoming_message,
                    on_error_callback=self._handle_channel_error,
                )
                
                if await self._ws_channel.connect():
                    channels_started.append("websocket")
                    self._active_channel = self._ws_channel
            
            if self.config.fs.enabled:
                self._fs_channel = FileSystemChannel(
                    config=self.config.fs,
                    on_message_callback=self._handle_incoming_message,
                    on_error_callback=self._handle_channel_error,
                )
                
                if await self._fs_channel.connect():
                    channels_started.append("filesystem")
                    
                    if not self._active_channel:
                        self._active_channel = self._fs_channel
            
            if self.config.http.enabled:
                self._http_channel = HTTPChannel(
                    config=self.config.http,
                    on_message_callback=self._handle_incoming_message,
                    on_error_callback=self._handle_channel_error,
                )
                
                if await self._http_channel.connect():
                    channels_started.append("http")
            
            if channels_started:
                self._status.active_channels = channels_started
                
                if len(channels_started) >= 2 or ChannelType.WEBSOCKET.value in channels_started:
                    self._update_state(ConnectionState.CONNECTED)
                else:
                    self._update_state(ConnectionState.DEGRADED)
                
                self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
                
                logger.info(f"Bridge started successfully. Active channels: {', '.join(channels_started)}")
                return True
            else:
                logger.error("Failed to start any channel")
                self._update_state(ConnectionState.ERROR)
                return False
                
        except Exception as e:
            logger.error(f"Bridge startup failed: {e}")
            self._update_state(ConnectionState.ERROR)
            if self._on_error:
                self._on_error(e)
            return False
    
    async def stop(self) -> None:
        """Stop the bridge gracefully."""
        logger.info("Stopping CODE Bridge...")
        
        self._running = False
        self._shutdown_event.set()
        
        if self._heartbeat_task:
            self._heartbeat_task.cancel()
            try:
                await self._heartbeat_task
            except asyncio.CancelledError:
                pass
        
        for channel in [self._ws_channel, self._fs_channel, self._http_channel]:
            if channel:
                try:
                    await channel.disconnect()
                except Exception as e:
                    logger.warning(f"Error disconnecting channel: {e}")
        
        self._active_channel = None
        self._update_state(ConnectionState.DISCONNECTED)
        
        logger.info("Bridge stopped")
    
    async def send_task(self, task: TaskRequestMessage) -> bool:
        """Send a task through the best available channel."""
        if not self.is_connected:
            logger.warning("Bridge not connected, cannot send task")
            return False
        
        try:
            sent = False
            
            if self._active_channel and await self._active_channel.is_available():
                sent = await self._active_channel.send(task)
            
            if not sent and self._fs_channel and await self._fs_channel.is_available():
                sent = await self._fs_channel.send(task)
            
            if not sent and self._http_channel and await self._http_channel.is_available():
                sent = await self._http_channel.send(task)
            
            if sent:
                self._status.tasks_sent += 1
                self._status.last_activity = datetime.now(timezone.utc).isoformat()
                self._pending_messages[task.message_id] = task
                logger.debug(f"Task sent: {task.payload.get('task_id')}")
            else:
                logger.error("Failed to send task through any channel")
                self._status.errors_count += 1
            
            return sent
            
        except Exception as e:
            logger.error(f"Error sending task: {e}")
            self._status.errors_count += 1
            if self._on_error:
                self._on_error(e)
            return False
    
    async def receive_result(self, timeout: float = 30.0) -> Optional[TaskResponseMessage]:
        """Wait for a task result."""
        if not self.is_connected:
            return None
        
        deadline = time.time() + timeout
        
        while time.time() < deadline:
            for channel in [self._ws_channel, self._fs_channel, self._http_channel]:
                if channel and await channel.is_available():
                    message = await channel.receive(timeout=1.0)
                    
                    if isinstance(message, TaskResponseMessage):
                        self._status.tasks_received += 1
                        
                        if message.message_id in self._pending_messages:
                            del self._pending_messages[message.message_id]
                        
                        if message.status == "completed":
                            self._status.tasks_completed += 1
                        else:
                            self._status.tasks_failed += 1
                        
                        return message
            
            await asyncio.sleep(0.5)
        
        return None
    
    async def wait_for_completion(
        self,
        task_id: str,
        timeout: float = 300.0,
        poll_interval: float = 1.0,
    ) -> Optional[TaskResponseMessage]:
        """Wait for a specific task to complete.
        
        Args:
            task_id: The task ID to wait for
            timeout: Maximum time to wait (seconds)
            poll_interval: Time between status checks (seconds)
        """
        start_time = time.time()
        
        while time.time() - start_time < timeout:
            if self._fs_channel:
                completed_dir = self._fs_channel._completed_dir
                task_file = completed_dir / f"{task_id}.json"
                
                if task_file.exists():
                    import json
                    
                    try:
                        data = json.loads(task_file.read_text(encoding="utf-8"))
                        message = TaskResponseMessage.from_dict(data)
                        self._status.tasks_received += 1
                        self._status.tasks_completed += 1
                        return message
                    except Exception as e:
                        logger.warning(f"Failed to read completed task: {e}")
            
            await asyncio.sleep(poll_interval)
        
        logger.warning(f"Timeout waiting for task {task_id}")
        return None
    
    async def get_status(self) -> BridgeStatus:
        """Get current bridge status."""
        if self._start_time:
            self._status.uptime_seconds = time.time() - self._start_time
        
        return self._status
    
    async def get_detailed_status(self) -> Dict[str, Any]:
        """Get detailed status including channel information."""
        base_status = (await self.get_status()).to_dict()
        
        channels_info = {}
        
        if self._ws_channel:
            channels_info["websocket"] = {
                "status": self._ws_channel.status.value,
                "available": await self._ws_channel.is_available(),
                "metrics": self._ws_channel.metrics.__dict__,
            }
        
        if self._fs_channel:
            channels_info["filesystem"] = {
                "status": self._fs_channel.status.value,
                "available": await self._fs_channel.is_available(),
                "queue_stats": self._fs_channel.get_queue_stats(),
            }
        
        if self._http_channel:
            channels_info["http"] = {
                "status": self._http_channel.status.value,
                "available": await self._http_channel.is_available(),
            }
        
        base_status["channels"] = channels_info
        base_status["pending_messages"] = len(self._pending_messages)
        
        return base_status
    
    async def _handle_incoming_message(self, message: BridgeMessage):
        """Handle incoming messages from any channel."""
        try:
            msg_type = message.message_type.value if hasattr(message.message_type, 'value') else str(message.message_type)
            
            if msg_type == MessageType.TASK_RESPONSE.value:
                response = TaskResponseMessage.from_dict(message.to_dict())
                
                if self._on_task_complete:
                    if asyncio.iscoroutinefunction(self._on_task_complete):
                        await self._on_task_complete(response)
                    else:
                        self._on_task_complete(response)
            
            elif msg_type == MessageType.ERROR.value:
                error_msg = ErrorMessage.from_dict(message.to_dict())
                logger.error(f"Received error from channel: {error_msg.error_message}")
                self._status.errors_count += 1
                
                if self._on_error:
                    error = RuntimeError(error_msg.error_message)
                    self._on_error(error)
            
            elif msg_type == MessageType.HEARTBEAT.value:
                pass
            
            self._status.last_activity = datetime.now(timezone.utc).isoformat()
            
        except Exception as e:
            logger.error(f"Error handling incoming message: {e}")
    
    async def _handle_channel_error(self, error: Exception):
        """Handle errors from channels."""
        logger.error(f"Channel error: {error}")
        self._status.errors_count += 1
        
        if self._on_error:
            self._on_error(error)
        
        await self._try_failover()
    
    async def _try_failover(self):
        """Try to switch to an alternative channel."""
        if not self._active_channel or not await self._active_channel.is_available():
            logger.info("Attempting channel failover...")
            
            for channel in [self._ws_channel, self._fs_channel, self._http_channel]:
                if channel and channel != self._active_channel:
                    if await channel.is_available():
                        self._active_channel = channel
                        logger.info(f"Failed over to {channel.channel_type.value} channel")
                        
                        if len([c for c in [self._ws_channel, self._fs_channel, self._http_channel]
                               if c and await c.is_available()]) < 2:
                            self._update_state(ConnectionState.DEGRADED)
                        break
    
    async def _heartbeat_loop(self):
        background_task = asyncio.create_task(self._background_heartbeat())
        try:
            await background_task
        except asyncio.CancelledError:
            pass
    
    async def _background_heartbeat(self):
        while self._running and not self._shutdown_event.is_set():
            try:
                if self._start_time:
                    self._status.uptime_seconds = time.time() - self._start_time
                
                available_channels = []
                
                for channel in [self._ws_channel, self._fs_channel, self._http_channel]:
                    if channel and await channel.is_available():
                        available_channels.append(channel.channel_type.value)
                
                self._status.active_channels = available_channels
                
                if len(available_channels) == 0:
                    if self._state != ConnectionState.DISCONNECTED:
                        self._update_state(ConnectionState.ERROR)
                elif len(available_channels) < 2 and self._state == ConnectionState.CONNECTED:
                    self._update_state(ConnectionState.DEGRADED)
                elif len(available_channels) >= 2 and self._state == ConnectionState.DEGRADED:
                    self._update_state(ConnectionState.CONNECTED)
                
                await asyncio.wait_for(
                    self._shutdown_event.wait(),
                    timeout=10.0
                )
                
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Heartbeat loop error: {e}")
                await asyncio.sleep(5)
    
    def _update_state(self, new_state: ConnectionState):
        old_state = self._state
        self._state = new_state
        self._status.state = new_state
        
        if old_state != new_state and self._on_status_change:
            self._on_status_change(new_state)
    
    def _ensure_directories(self):
        self.config.ensure_directories()
