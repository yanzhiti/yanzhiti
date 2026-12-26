# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Digital Twin module for industrial equipment modeling and predictive maintenance.

Provides device modeling, state synchronization, and Remaining Useful Life (RUL)
prediction for industrial equipment digital twins.

References:
- ISO 23247: Digital Twin Framework for Manufacturing
- IEEE PHM Data Challenge: RUL Prediction Methods
- NASA C-MAPSS Turbofan Degradation Dataset
"""

from src.yanzhiti.industrial.digital_twin.device_model import (
    ActuatorDefinition,
    DeviceCategory,
    DeviceHealth,
    DeviceManager,
    DeviceModel,
    DeviceState,
    HealthStatus,
    MaintenanceRecord,
    MaintenanceType,
    PropertySpec,
    SensorDefinition,
    SensorType,
)
from src.yanzhiti.industrial.digital_twin.rul_predictor import (
    DegradationCurve,
    DegradationModel,
    FailureMode,
    HealthIndicator,
    MaintenanceRecommendation,
    MaintenanceUrgency,
    PredictionHistory,
    RULPrediction,
    RULPredictor,
)
from src.yanzhiti.industrial.digital_twin.state_sync import (
    ConflictResolution,
    StateDelta,
    StateSnapshot,
    StateSynchronizer,
    SyncConfig,
    SyncDirection,
    SyncEvent,
    SyncPolicy,
    SyncState,
    SyncStatus,
)

__all__ = [
    # Device Model
    "DeviceCategory",
    "DeviceState",
    "HealthStatus",
    "SensorType",
    "MaintenanceType",
    "PropertySpec",
    "SensorDefinition",
    "ActuatorDefinition",
    "MaintenanceRecord",
    "DeviceHealth",
    "DeviceModel",
    "DeviceManager",
    # State Sync
    "SyncPolicy",
    "SyncDirection",
    "SyncStatus",
    "ConflictResolution",
    "StateSnapshot",
    "StateDelta",
    "SyncConfig",
    "SyncEvent",
    "SyncState",
    "StateSynchronizer",
    # RUL Predictor
    "DegradationModel",
    "MaintenanceUrgency",
    "FailureMode",
    "HealthIndicator",
    "RULPrediction",
    "DegradationCurve",
    "MaintenanceRecommendation",
    "PredictionHistory",
    "RULPredictor",
]
