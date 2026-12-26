# -*- coding: utf-8 -*-
"""XINGZIER-CODE Bridge - Bidirectional Communication with Codex CLI.

Robust communication layer supporting:
- WebSocket real-time channel
- File system reliable queue
- HTTP fallback channel
- Automatic reconnection and recovery
"""

from .config import (
    BridgeConfig,
    WSConfig,
    FSConfig,
    HTTPConfig,
    ReconnectConfig,
    RecoveryConfig,
    CodexConfig,
)
from .messages import (
    MessageType,
    BridgeMessage,
    TaskRequestMessage,
    TaskResponseMessage,
    HeartbeatMessage,
    ErrorMessage,
    create_message_id,
)
from .bridge import CODEBridge, BridgeStatus, ConnectionState
from .channels import (
    ChannelType,
    BaseChannel,
    WebSocketChannel,
    FileSystemChannel,
    HTTPChannel,
)

__all__ = [
    "BridgeConfig",
    "WSConfig",
    "FSConfig",
    "HTTPConfig",
    "ReconnectConfig",
    "RecoveryConfig",
    "CodexConfig",
    "MessageType",
    "BridgeMessage",
    "TaskRequestMessage",
    "TaskResponseMessage",
    "HeartbeatMessage",
    "ErrorMessage",
    "create_message_id",
    "CODEBridge",
    "BridgeStatus",
    "ConnectionState",
    "ChannelType",
    "BaseChannel",
    "WebSocketChannel",
    "FileSystemChannel",
    "HTTPChannel",
]

__version__ = "0.1.0"
