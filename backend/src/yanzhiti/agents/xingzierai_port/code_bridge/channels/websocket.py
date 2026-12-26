# -*- coding: utf-8 -*-
"""WebSocket channel implementation for CODE Bridge."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from .base import BaseChannel, ChannelStatus, ChannelType
from ..messages import BridgeMessage, validate_message

logger = logging.getLogger(__name__)


class WebSocketChannel(BaseChannel):
    """WebSocket real-time communication channel.
    
    Features:
    - Real-time bidirectional communication
    - Automatic reconnection with exponential backoff
    - Heartbeat/ping-pong keepalive
    - Message queue for offline buffering
    """
    
    def __init__(
        self,
        config: Any,
        on_message_callback: Optional[Callable[[BridgeMessage], None]] = None,
        on_error_callback: Optional[Callable[[Exception], None]] = None,
        on_status_change: Optional[Callable[[ChannelStatus, ChannelStatus], None]] = None,
    ):
        super().__init__(
            channel_type=ChannelType.WEBSOCKET,
            config=config,
            on_message_callback=on_message_callback,
            on_error_callback=on_error_callback,
        )
        
        self._on_status_change = on_status_change
        self._ws = None
        self._receive_queue: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._send_buffer: list = []
        self._running = False
        self._ping_task: Optional[asyncio.Task] = None
        self._receive_task: Optional[asyncio.Task] = None
    
    @property
    def uri(self) -> str:
        return f"ws://{self.config.host}:{self.config.port}/bridge"
    
    async def connect(self) -> bool:
        try:
            self._update_status(ChannelStatus.CONNECTING)
            
            import websockets
            
            self._ws = await websockets.connect(
                self.uri,
                ping_interval=self.config.ping_interval,
                pong_timeout=self.config.pong_timeout,
                close_timeout=10.0,
            )
            
            self._update_status(ChannelStatus.CONNECTED)
            self._running = True
            
            self._ping_task = asyncio.create_task(self._heartbeat_loop())
            self._receive_task = asyncio.create_task(self._receive_loop())
            
            logger.info(f"WebSocket connected to {self.uri}")
            
            if self._send_buffer:
                logger.info(f"Sending {len(self._send_buffer)} buffered messages")
                for msg in self._send_buffer:
                    await self.send(msg)
                self._send_buffer.clear()
            
            return True
            
        except Exception as e:
            logger.error(f"WebSocket connection failed: {e}")
            self._update_status(ChannelStatus.FAILED)
            self._record_error()
            if self._on_error:
                self._on_error(e)
            return False
    
    async def disconnect(self) -> None:
        self._running = False
        
        if self._ping_task:
            self._ping_task.cancel()
            try:
                await self._ping_task
            except asyncio.CancelledError:
                pass
        
        if self._receive_task:
            self._receive_task.cancel()
            try:
                await self._receive_task
            except asyncio.CancelledError:
                pass
        
        if self._ws:
            try:
                await self._ws.close()
            except Exception as e:
                logger.warning(f"Error closing WebSocket: {e}")
            self._ws = None
        
        self._update_status(ChannelStatus.DISCONNECTED)
        logger.info("WebSocket disconnected")
    
    async def send(self, message: BridgeMessage) -> bool:
        if not self._ws or self._status != ChannelStatus.CONNECTED:
            logger.warning("WebSocket not connected, buffering message")
            self._send_buffer.append(message)
            return False
        
        try:
            data = message.to_json()
            await self._ws.send(data)
            self._update_metrics_sent(len(data))
            return True
            
        except Exception as e:
            logger.error(f"Failed to send WebSocket message: {e}")
            self._record_error()
            self._send_buffer.append(message)
            
            if self._on_error:
                self._on_error(e)
            return False
    
    async def receive(self, timeout: float = 30.0) -> Optional[BridgeMessage]:
        try:
            data = await asyncio.wait_for(
                self._receive_queue.get(),
                timeout=timeout
            )
            
            if isinstance(data, BridgeMessage):
                self._update_metrics_received(len(data.to_json()))
                return data
                
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.error(f"Error receiving from WebSocket: {e}")
            self._record_error()
        
        return None
    
    async def is_available(self) -> bool:
        return (
            self._status == ChannelStatus.CONNECTED and
            self._ws is not None and
            self._ws.open
        )
    
    async def _receive_loop(self):
        while self._running and self._ws:
            try:
                data = await self._ws.recv()
                
                if isinstance(data, (str, bytes)):
                    if isinstance(data, bytes):
                        data = data.decode('utf-8')
                    
                    try:
                        msg_dict = json.loads(data)
                        message = BridgeMessage.from_dict(msg_dict)
                        
                        if validate_message(message):
                            await self.receive_queue.put(message)
                            await self.handle_message(message)
                        else:
                            logger.warning("Received invalid message format")
                            
                    except json.JSONDecodeError as e:
                        logger.error(f"Failed to parse JSON message: {e}")
                        self._record_error()
                        
            except Exception as e:
                if self._running:
                    logger.error(f"WebSocket receive error: {e}")
                    self._record_error()
                    await asyncio.sleep(1)
    
    async def _heartbeat_loop(self):
        while self._running:
            try:
                await asyncio.sleep(self.config.ping_interval)
                
                if self._ws and self._ws.open:
                    from ..messages import HeartbeatMessage
                    heartbeat = HeartbeatMessage()
                    await self.send(heartbeat)
                    
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Heartbeat error: {e}")
    
    def _update_status(self, new_status: ChannelStatus):
        old_status = self._status
        self._status = new_status
        
        if old_status != new_status and self._on_status_change:
            self._on_status_change(old_status, new_status)
    
    def get_detailed_status(self) -> Dict[str, Any]:
        info = self.get_status_info()
        info["uri"] = self.uri
        info["buffered_messages"] = len(self._send_buffer)
        info["queue_size"] = self._receive_queue.qsize()
        return info
