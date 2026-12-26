# -*- coding: utf-8 -*-
"""Base channel class for CODE Bridge."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from ..messages import BridgeMessage

logger = logging.getLogger(__name__)


class ChannelType(str, Enum):
    """Channel type enumeration."""
    WEBSOCKET = "websocket"
    FILESYSTEM = "filesystem"
    HTTP = "http"


class ChannelStatus(str, Enum):
    """Channel status enumeration."""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    FAILED = "failed"
    ERROR = "error"


@dataclass
class ChannelMetrics:
    """Channel performance metrics."""
    messages_sent: int = 0
    messages_received: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    errors_count: int = 0
    last_message_time: Optional[str] = None
    avg_latency_ms: float = 0.0


class BaseChannel(ABC):
    """Abstract base class for communication channels.
    
    All channels must implement:
    - connect(): Establish connection
    - disconnect(): Close connection
    - send(message): Send a message
    - receive() -> Optional[Message]: Receive a message
    - status -> ChannelStatus: Current channel status
    """
    
    def __init__(
        self,
        channel_type: ChannelType,
        config: Any,
        on_message_callback: Optional[Callable[[BridgeMessage], None]] = None,
        on_error_callback: Optional[Callable[[Exception], None]] = None,
    ):
        self.channel_type = channel_type
        self.config = config
        self._status = ChannelStatus.DISCONNECTED
        self._metrics = ChannelMetrics()
        self._on_message = on_message_callback
        self._on_error = on_error_callback
        self._message_handlers: Dict[str, Callable] = {}
    
    @property
    def status(self) -> ChannelStatus:
        return self._status
    
    @property
    def metrics(self) -> ChannelMetrics:
        return self._metrics
    
    @abstractmethod
    async def connect(self) -> bool:
        """Establish connection to the channel endpoint."""
        pass
    
    @abstractmethod
    async def disconnect(self) -> None:
        """Close connection and cleanup resources."""
        pass
    
    @abstractmethod
    async def send(self, message: BridgeMessage) -> bool:
        """Send a message through this channel.
        
        Returns True if sent successfully, False otherwise.
        """
        pass
    
    @abstractmethod
    async def receive(self, timeout: float = 30.0) -> Optional[BridgeMessage]:
        """Receive a message from this channel.
        
        Args:
            timeout: Maximum time to wait for a message (seconds)
            
        Returns:
            BridgeMessage if received, None if timeout or error
        """
        pass
    
    @abstractmethod
    async def is_available(self) -> bool:
        """Check if the channel is available for use."""
        pass
    
    def register_handler(
        self,
        message_type: str,
        handler: Callable[[BridgeMessage], Any],
    ):
        """Register a message type handler."""
        self._message_handlers[message_type] = handler
    
    async def handle_message(self, message: BridgeMessage):
        """Handle an incoming message by dispatching to registered handlers."""
        try:
            msg_type = message.message_type.value if hasattr(message.message_type, 'value') else str(message.message_type)
            
            handler = self._message_handlers.get(msg_type)
            if handler:
                result = await handler(message) if asyncio.iscoroutinefunction(handler) else handler(message)
                return result
            
            if self._on_message:
                if asyncio.iscoroutinefunction(self._on_message):
                    await self._on_message(message)
                else:
                    self._on_message(message)
                    
        except Exception as e:
            logger.error(f"Error handling message: {e}")
            if self._on_error:
                self._on_error(e)
    
    def _update_metrics_sent(self, message_size: int):
        """Update send metrics."""
        self._metrics.messages_sent += 1
        self._metrics.bytes_sent += message_size
        from datetime import datetime, timezone
        self._metrics.last_message_time = datetime.now(timezone.utc).isoformat()
    
    def _update_metrics_received(self, message_size: int):
        """Update receive metrics."""
        self._metrics.messages_received += 1
        self._metrics.bytes_received += message_size
    
    def _record_error(self):
        """Record an error in metrics."""
        self._metrics.errors_count += 1
    
    def get_status_info(self) -> Dict[str, Any]:
        """Get detailed status information."""
        return {
            "channel_type": self.channel_type.value,
            "status": self._status.value,
            "metrics": {
                "messages_sent": self._metrics.messages_sent,
                "messages_received": self._metrics.messages_received,
                "bytes_sent": self._metrics.bytes_sent,
                "bytes_received": self._metrics.bytes_received,
                "errors_count": self._metrics.errors_count,
                "last_message_time": self._metrics.last_message_time,
            }
        }
