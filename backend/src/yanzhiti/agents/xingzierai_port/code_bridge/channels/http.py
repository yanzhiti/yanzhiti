# -*- coding: utf-8 -*-
"""HTTP fallback channel implementation for CODE Bridge."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import aiohttp

from .base import BaseChannel, ChannelStatus, ChannelType
from ..messages import BridgeMessage, validate_message

logger = logging.getLogger(__name__)


class HTTPChannel(BaseChannel):
    """HTTP REST API fallback channel.
    
    Features:
    - RESTful API interface
    - JSON message format
    - Automatic retry on failure
    - Timeout handling
    """
    
    def __init__(
        self,
        config: Any,
        on_message_callback: Optional[Callable[[BridgeMessage], None]] = None,
        on_error_callback: Optional[Callable[[Exception], None]] = None,
    ):
        super().__init__(
            channel_type=ChannelType.HTTP,
            config=config,
            on_message_callback=on_message_callback,
            on_error_callback=on_error_callback,
        )
        
        self._session: Optional[aiohttp.ClientSession] = None
        self._base_url = f"http://{self.config.host}:{self.config.port}{self.config.api_prefix}"
        self._running = False
    
    @property
    def base_url(self) -> str:
        return self._base_url
    
    async def connect(self) -> bool:
        try:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=30),
                headers={"Content-Type": "application/json"},
            )
            
            self._update_status(ChannelStatus.CONNECTED)
            self._running = True
            
            logger.info(f"HTTP channel connected at {self._base_url}")
            return True
            
        except Exception as e:
            logger.error(f"HTTP channel connection failed: {e}")
            self._update_status(ChannelStatus.FAILED)
            return False
    
    async def disconnect(self) -> None:
        self._running = False
        
        if self._session:
            await self._session.close()
            self._session = None
        
        self._update_status(ChannelStatus.DISCONNECTED)
        logger.info("HTTP channel disconnected")
    
    async def send(self, message: BridgeMessage) -> bool:
        if not self._session or self._status != ChannelStatus.CONNECTED:
            logger.warning("HTTP channel not connected")
            return False
        
        try:
            url = f"{self._base_url}/messages"
            data = message.to_json()
            
            async with self._session.post(url, data=data) as response:
                if response.status == 200 or response.status == 201:
                    self._update_metrics_sent(len(data))
                    return True
                else:
                    error_text = await response.text()
                    logger.error(f"HTTP POST failed: {response.status} - {error_text}")
                    self._record_error()
                    return False
                    
        except Exception as e:
            logger.error(f"Failed to send via HTTP: {e}")
            self._record_error()
            
            if self._on_error:
                self._on_error(e)
            return False
    
    async def receive(self, timeout: float = 30.0) -> Optional[BridgeMessage]:
        if not self._session or self._status != ChannelStatus.CONNECTED:
            return None
        
        try:
            url = f"{self._base_url}/messages/pending"
            
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=timeout)) as response:
                if response.status == 200:
                    data = await response.json()
                    
                    if isinstance(data, list):
                        for msg_data in data[:1]:
                            message = BridgeMessage.from_dict(msg_data)
                            if validate_message(message):
                                self._update_metrics_received(len(json.dumps(msg_data)))
                                
                                ack_url = f"{self._base_url}/messages/{message.message_id}/ack"
                                async with self._session.post(ack_url) as _:
                                    pass
                                
                                await self.handle_message(message)
                                return message
                    elif isinstance(data, dict):
                        message = BridgeMessage.from_dict(data)
                        if validate_message(message):
                            self._update_metrics_received(len(json.dumps(data)))
                            await self.handle_message(message)
                            return message
                            
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.error(f"Error receiving from HTTP: {e}")
            self._record_error()
        
        return None
    
    async def is_available(self) -> bool:
        if not self._session or self._status != ChannelStatus.CONNECTED:
            return False
        
        try:
            url = f"{self._base_url}/health"
            async with self._session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as response:
                return response.status == 200
        except Exception:
            return False
    
    async def get_status_api(self) -> Optional[Dict[str, Any]]:
        """Get status from the remote endpoint."""
        if not self._session:
            return None
        
        try:
            url = f"{self._base_url}/status"
            async with self._session.get(url) as response:
                if response.status == 200:
                    return await response.json()
        except Exception as e:
            logger.warning(f"Failed to get status from API: {e}")
        
        return None
    
    def _update_status(self, new_status: ChannelStatus):
        self._status = new_status
