# -*- coding: utf-8 -*-
"""Trae IDE Communication Integration for src.yanzhiti.agents.xingzierai_port Agent.

This module provides integration between src.yanzhiti.agents.xingzierai_port Agent and Trae IDE
via the Unified Communicator, enabling automatic bidirectional communication.

Features:
- Automatic message forwarding between Agent and Trae
- Event-driven message handling
- Status monitoring and reporting
- Integration with agent memory
"""

import asyncio
import logging
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING

from ..comm import (
    UnifiedCommunicator,
    Message,
    MessageType,
    get_communicator,
    send_to_trae,
    on_message,
)

if TYPE_CHECKING:
    from ..agents.react_agent import XingzierAIAgent

logger = logging.getLogger(__name__)


class TraeCommunicationMixin:
    """Mixin for integrating Trae IDE communication with src.yanzhiti.agents.xingzierai_port Agent.
    
    This mixin provides:
    - Automatic message forwarding
    - Event-driven message handling
    - Status reporting
    - Integration with agent memory
    
    Usage:
        class XingzierAIAgent(TraeCommunicationMixin, ReActAgent):
            pass
        
        agent = XingzierAIAgent(config)
        await agent.start_trae_communication()
    """
    
    def __init__(self, *args, **kwargs):
        """Initialize communication mixin."""
        super().__init__(*args, **kwargs)
        
        # Communication state
        self._comm: Optional[UnifiedCommunicator] = None
        self._comm_running = False
        self._comm_task: Optional[asyncio.Task] = None
        
        # Message handlers
        self._trae_message_handlers: List[Callable[[Message], Any]] = []
        
        # Statistics
        self._messages_sent = 0
        self._messages_received = 0
        
        logger.info("TraeCommunicationMixin initialized")
    
    async def start_trae_communication(
        self,
        host: str = "localhost",
        port: int = 8080,
        auto_reconnect: bool = True,
    ):
        """Start Trae IDE communication.
        
        Args:
            host: Trae IDE host address
            port: Trae IDE WebSocket port
            auto_reconnect: Enable auto-reconnection
        """
        if self._comm_running:
            logger.warning("Trae communication already running")
            return
        
        logger.info(f"Starting Trae communication to {host}:{port}")
        
        # Create communicator
        self._comm = UnifiedCommunicator(
            trae_host=host,
            trae_port=port,
            auto_reconnect=auto_reconnect,
        )
        
        # Register message handler
        self._comm.on_message(self._handle_trae_message)
        self._comm.on_status(self._handle_status_change)
        
        # Start communicator
        await self._comm.start_all()
        self._comm_running = True
        
        logger.info("Trae communication started")
    
    async def stop_trae_communication(self):
        """Stop Trae IDE communication."""
        if not self._comm_running:
            return
        
        logger.info("Stopping Trae communication...")
        
        await self._comm.stop_all()
        self._comm_running = False
        
        logger.info("Trae communication stopped")
    
    def on_trae_message(self, handler: Callable[[Message], Any]):
        """Register handler for Trae messages.
        
        Args:
            handler: Callback function that receives Message objects
        """
        self._trae_message_handlers.append(handler)
        logger.info(f"Registered Trae message handler: {handler.__name__}")
    
    async def send_to_trae(
        self,
        content: str,
        msg_type: MessageType = MessageType.TEXT,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """Send message to Trae IDE.
        
        Args:
            content: Message content
            msg_type: Message type
            metadata: Optional metadata
        
        Returns:
            bool: True if message was sent successfully
        """
        if not self._comm_running:
            logger.warning("Cannot send: Trae communication not running")
            return False
        
        try:
            success = await self._comm.send_to_trae(content, msg_type, metadata)
            if success:
                self._messages_sent += 1
                logger.info(f"Sent to Trae: {content[:50]}...")
            return success
        except Exception as e:
            logger.error(f"Failed to send to Trae: {e}")
            return False
    
    async def _handle_trae_message(self, msg: Message):
        """Handle incoming message from Trae.
        
        Args:
            msg: Received message
        """
        self._messages_received += 1
        logger.info(f"Received from Trae: {msg.content[:50]}...")
        
        # Call registered handlers
        for handler in self._trae_message_handlers:
            try:
                if asyncio.iscoroutinefunction(handler):
                    await handler(msg)
                else:
                    handler(msg)
            except Exception as e:
                logger.error(f"Trae message handler error: {e}")
        
        # Auto-forward to agent if it's a text message
        if msg.msg_type == MessageType.TEXT and hasattr(self, 'handle_user_message'):
            try:
                await self.handle_user_message(msg.content)
            except Exception as e:
                logger.error(f"Failed to forward message to agent: {e}")
    
    def _handle_status_change(self, status: str):
        """Handle communication status change.
        
        Args:
            status: New status
        """
        logger.info(f"Trae communication status: {status}")
        
        # Log statistics on disconnect
        if status == "disconnected":
            logger.info(
                f"Communication statistics: "
                f"sent={self._messages_sent}, "
                f"received={self._messages_received}"
            )
    
    def get_communication_stats(self) -> Dict[str, int]:
        """Get communication statistics.
        
        Returns:
            Dict with statistics
        """
        return {
            "messages_sent": self._messages_sent,
            "messages_received": self._messages_received,
            "is_running": self._comm_running,
        }
    
    async def send_progress_report(
        self,
        progress: str,
        completed: int = 0,
        total: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """Send progress report to Trae.
        
        Args:
            progress: Progress description
            completed: Number of completed items
            total: Total number of items
            metadata: Optional metadata
        """
        if total > 0:
            percentage = (completed / total) * 100
            content = f"progress: {progress} ({completed}/{total}, {percentage:.1f}%)"
        else:
            content = f"progress: {progress}"
        
        meta = metadata or {}
        if completed and total:
            meta.update({
                "progress_completed": completed,
                "progress_total": total,
            })
        
        await self.send_to_trae(content, MessageType.STATUS, meta)
    
    async def send_error_report(
        self,
        error: str,
        error_type: str = "general",
        metadata: Optional[Dict[str, Any]] = None,
    ):
        """Send error report to Trae.
        
        Args:
            error: Error description
            error_type: Type of error
            metadata: Optional metadata
        """
        content = f"閿欒 [{error_type}]: {error}"
        meta = metadata or {"error_type": error_type}
        
        await self.send_to_trae(content, MessageType.ERROR, meta)


class AutoCommunicationManager:
    """Automatic communication manager for src.yanzhiti.agents.xingzierai_port Agent.
    
    This class manages automatic communication between src.yanzhiti.agents.xingzierai_port Agent
    and Trae IDE, providing:
    - Automatic connection on agent startup
    - Message forwarding
    - Status monitoring
    - Auto-recovery
    
    Usage:
        manager = AutoCommunicationManager(agent)
        await manager.start()
    """
    
    def __init__(
        self,
        agent: "XingzierAIAgent",
        host: str = "localhost",
        port: int = 8080,
        auto_reconnect: bool = True,
    ):
        """Initialize communication manager.
        
        Args:
            agent: src.yanzhiti.agents.xingzierai_port Agent instance
            host: Trae IDE host address
            port: Trae IDE WebSocket port
            auto_reconnect: Enable auto-reconnection
        """
        self.agent = agent
        self.host = host
        self.port = port
        self.auto_reconnect = auto_reconnect
        
        self._comm: Optional[UnifiedCommunicator] = None
        self._running = False
        
        logger.info(f"AutoCommunicationManager initialized for agent {agent.name}")
    
    async def start(self):
        """Start automatic communication."""
        if self._running:
            logger.warning("Communication manager already running")
            return
        
        logger.info(f"Starting automatic communication to {self.host}:{self.port}")
        
        # Create communicator
        self._comm = UnifiedCommunicator(
            trae_host=self.host,
            trae_port=self.port,
            auto_reconnect=self.auto_reconnect,
        )
        
        # Register handlers
        self._comm.on_message(self._on_message)
        self._comm.on_status(self._on_status)
        
        # Start communicator
        await self._comm.start_all()
        self._running = True
        
        # Send startup notification
        await self._comm.send_to_trae(
            f"Agent '{self.agent.name}' started and ready for communication",
            MessageType.STATUS,
        )
        
        logger.info("Automatic communication started")
    
    async def stop(self):
        """Stop automatic communication."""
        if not self._running:
            return
        
        logger.info("Stopping automatic communication...")
        
        # Send shutdown notification
        if self._comm:
            try:
                await self._comm.send_to_trae(
                    f"Agent '{self.agent.name}' stopping communication",
                    MessageType.STATUS,
                )
            except Exception as e:
                logger.error(f"Failed to send shutdown notification: {e}")
        
        await self._comm.stop_all()
        self._running = False
        
        logger.info("Automatic communication stopped")
    
    async def _on_message(self, msg: Message):
        """Handle incoming message.
        
        Args:
            msg: Received message
        """
        logger.info(f"Received message from Trae: {msg.content[:50]}...")
        
        # Forward to agent
        if hasattr(self.agent, 'handle_user_message'):
            try:
                await self.agent.handle_user_message(msg.content)
            except Exception as e:
                logger.error(f"Failed to forward message to agent: {e}")
    
    def _on_status(self, status: str):
        """Handle status change.
        
        Args:
            status: New status
        """
        logger.info(f"Communication status: {status}")
    
    async def send_message(self, content: str, **kwargs):
        """Send message to Trae.
        
        Args:
            content: Message content
            **kwargs: Additional arguments
        
        Returns:
            bool: True if message was sent
        """
        if not self._running or not self._comm:
            logger.warning("Cannot send: communication not running")
            return False
        
        return await self._comm.send_to_trae(content, **kwargs)


# Convenience functions
_default_manager: Optional[AutoCommunicationManager] = None


def setup_agent_communication(
    agent: "XingzierAIAgent",
    host: str = "localhost",
    port: int = 8080,
    auto_reconnect: bool = True,
) -> AutoCommunicationManager:
    """Setup automatic communication for agent.
    
    Args:
        agent: src.yanzhiti.agents.xingzierai_port Agent instance
        host: Trae IDE host address
        port: Trae IDE WebSocket port
        auto_reconnect: Enable auto-reconnection
    
    Returns:
        AutoCommunicationManager instance
    """
    global _default_manager
    _default_manager = AutoCommunicationManager(
        agent,
        host=host,
        port=port,
        auto_reconnect=auto_reconnect,
    )
    
    logger.info(f"Setup communication for agent {agent.name}")
    return _default_manager


async def start_agent_communication(agent: "XingzierAIAgent"):
    """Start communication for agent if setup.
    
    Args:
        agent: src.yanzhiti.agents.xingzierai_port Agent instance
    """
    global _default_manager
    if _default_manager and _default_manager.agent is agent:
        await _default_manager.start()
    else:
        logger.warning("Communication not setup for this agent")


async def stop_agent_communication(agent: "XingzierAIAgent"):
    """Stop communication for agent if setup.
    
    Args:
        agent: src.yanzhiti.agents.xingzierai_port Agent instance
    """
    global _default_manager
    if _default_manager and _default_manager.agent is agent:
        await _default_manager.stop()
