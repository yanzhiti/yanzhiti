# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Industrial Communication Protocols.

Defines standard message formats, event schemas, and communication
protocols for inter-module and external system integration.

Includes:
- Message schemas for inter-module communication
- Event bus for pub-sub coordination
- OPC-UA adapter for industrial device communication
- MQTT adapter for lightweight pub-sub messaging
- Modbus adapter for PLC and sensor communication
"""

from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType
from src.yanzhiti.industrial.protocols.messages import (
    AnomalyResult,
    BaseMessage,
    EdgeDeployRequest,
    EdgeDeployResult,
    MessageStatus,
    RAGQuery,
    RAGResponse,
    SafetyAlert,
    Severity,
)
from src.yanzhiti.industrial.protocols.modbus_adapter import (
    ModbusClient,
    ModbusCoil,
    ModbusConfig,
    ModbusConnectionStatus,
    ModbusDataType,
    ModbusExceptionCode,
    ModbusFunctionCode,
    ModbusPollConfig,
    ModbusReadResult,
    ModbusRegister,
    ModbusStats,
    ModbusTransport,
    ModbusWriteResult,
)
from src.yanzhiti.industrial.protocols.mqtt_adapter import (
    MessageHandler,
    MQTTClient,
    MQTTConfig,
    MQTTConnectionStatus,
    MQTTMessage,
    MQTTPublishResult,
    MQTTQoS,
    MQTTReasonCode,
    MQTTStats,
    MQTTSubscription,
    MQTTVersion,
    MQTTWill,
)
from src.yanzhiti.industrial.protocols.opcua_adapter import (
    ConnectionStatus as OPCUAConnectionStatus,
)
from src.yanzhiti.industrial.protocols.opcua_adapter import (
    NodeClass,
    OPCUAClient,
    OPCUAConfig,
    OPCUADataValue,
    OPCUAMonitoredItem,
    OPCUANode,
    OPCUASecurityMode,
    OPCUASecurityPolicy,
    OPCUASubscriptionConfig,
    OPCUAWriteResult,
    SubscriptionMode,
)

__all__ = [
    # Messages
    "BaseMessage",
    "Severity",
    "MessageStatus",
    "AnomalyResult",
    "RAGQuery",
    "RAGResponse",
    "EdgeDeployRequest",
    "EdgeDeployResult",
    "SafetyAlert",
    # Events
    "Event",
    "EventBus",
    "EventType",
    # OPC-UA
    "OPCUAClient",
    "OPCUAConfig",
    "OPCUASecurityMode",
    "OPCUASecurityPolicy",
    "NodeClass",
    "SubscriptionMode",
    "OPCUAConnectionStatus",
    "OPCUANode",
    "OPCUADataValue",
    "OPCUASubscriptionConfig",
    "OPCUAMonitoredItem",
    "OPCUAWriteResult",
    # MQTT
    "MQTTClient",
    "MQTTConfig",
    "MQTTQoS",
    "MQTTVersion",
    "MQTTConnectionStatus",
    "MQTTReasonCode",
    "MQTTMessage",
    "MQTTWill",
    "MQTTSubscription",
    "MQTTPublishResult",
    "MQTTStats",
    "MessageHandler",
    # Modbus
    "ModbusClient",
    "ModbusConfig",
    "ModbusTransport",
    "ModbusFunctionCode",
    "ModbusDataType",
    "ModbusExceptionCode",
    "ModbusConnectionStatus",
    "ModbusCoil",
    "ModbusRegister",
    "ModbusReadResult",
    "ModbusWriteResult",
    "ModbusPollConfig",
    "ModbusStats",
]
