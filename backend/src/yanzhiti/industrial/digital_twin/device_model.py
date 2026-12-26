# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Device Model for Digital Twin.

Provides comprehensive device modeling with:
- Hierarchical device structure (plant → line → machine → component)
- Sensor and actuator definitions
- Device health state machine
- Property specifications with ranges and units
- Maintenance history tracking

References:
- DT-PdM: Digital Twin-based Predictive Maintenance (Tao et al., 2019)
- Asset Administration Shell (AAS) - Industry 4.0
- ISO 23247: Digital Twin Framework for Manufacturing
"""

from __future__ import annotations

import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

class DeviceCategory(StrEnum):
    """Category of industrial device."""
    PLANT = "plant"
    PRODUCTION_LINE = "production_line"
    MACHINE = "machine"
    COMPONENT = "component"
    SENSOR = "sensor"
    ACTUATOR = "actuator"


class DeviceState(StrEnum):
    """Device operational state."""
    OFFLINE = "offline"
    STARTING = "starting"
    IDLE = "idle"
    RUNNING = "running"
    WARNING = "warning"
    FAULT = "fault"
    MAINTENANCE = "maintenance"
    SHUTDOWN = "shutdown"


class HealthStatus(StrEnum):
    """Device health status."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    CRITICAL = "critical"
    FAILED = "failed"
    UNKNOWN = "unknown"


class SensorType(StrEnum):
    """Type of sensor."""
    TEMPERATURE = "temperature"
    PRESSURE = "pressure"
    VIBRATION = "vibration"
    FLOW = "flow"
    LEVEL = "level"
    VOLTAGE = "voltage"
    CURRENT = "current"
    POWER = "power"
    SPEED = "speed"
    POSITION = "position"
    HUMIDITY = "humidity"
    ACOUSTIC = "acoustic"
    CUSTOM = "custom"


class MaintenanceType(StrEnum):
    """Type of maintenance."""
    PREVENTIVE = "preventive"
    CORRECTIVE = "corrective"
    PREDICTIVE = "predictive"
    EMERGENCY = "emergency"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class PropertySpec(BaseModel):
    """Specification for a device property."""
    name: str
    value: Any = None
    unit: str = ""
    min_value: float | None = None
    max_value: float | None = None
    description: str = ""
    data_type: str = "float"  # float, int, bool, str
    update_frequency: float = 1.0  # seconds


class SensorDefinition(BaseModel):
    """Definition of a sensor attached to a device."""
    sensor_id: str = ""
    name: str = ""
    sensor_type: SensorType = SensorType.TEMPERATURE
    unit: str = ""
    sample_rate: float = 1.0  # Hz
    range_min: float | None = None
    range_max: float | None = None
    accuracy: float | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class ActuatorDefinition(BaseModel):
    """Definition of an actuator attached to a device."""
    actuator_id: str = ""
    name: str = ""
    actuator_type: str = ""
    command_topic: str = ""
    feedback_topic: str = ""
    range_min: float | None = None
    range_max: float | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class MaintenanceRecord(BaseModel):
    """A maintenance record for a device."""
    record_id: str = ""
    maintenance_type: MaintenanceType = MaintenanceType.PREVENTIVE
    description: str = ""
    performed_by: str = ""
    start_time: float = Field(default_factory=time.time)
    end_time: float | None = None
    parts_replaced: list[str] = Field(default_factory=list)
    cost: float = 0.0
    notes: str = ""


class DeviceHealth(BaseModel):
    """Device health assessment."""
    status: HealthStatus = HealthStatus.UNKNOWN
    health_score: float = 100.0  # 0-100
    degradation_rate: float = 0.0  # % per hour
    estimated_remaining_life_hours: float | None = None
    last_assessment_time: float = Field(default_factory=time.time)
    contributing_factors: list[str] = Field(default_factory=list)


class DeviceModel(BaseModel):
    """A digital twin device model."""
    device_id: str = ""
    name: str = ""
    category: DeviceCategory = DeviceCategory.MACHINE
    state: DeviceState = DeviceState.OFFLINE
    # Hierarchy
    parent_id: str | None = None
    children_ids: list[str] = Field(default_factory=list)
    # Properties
    properties: dict[str, PropertySpec] = Field(default_factory=dict)
    sensors: dict[str, SensorDefinition] = Field(default_factory=dict)
    actuators: dict[str, ActuatorDefinition] = Field(default_factory=dict)
    # Health
    health: DeviceHealth = Field(default_factory=DeviceHealth)
    # Maintenance
    maintenance_history: list[MaintenanceRecord] = Field(default_factory=list)
    total_operating_hours: float = 0.0
    total_cycles: int = 0
    # Metadata
    manufacturer: str = ""
    model_number: str = ""
    serial_number: str = ""
    installation_date: float | None = None
    location: str = ""
    tags: dict[str, str] = Field(default_factory=dict)
    creation_time: float = Field(default_factory=time.time)
    last_update_time: float = Field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Device Manager
# ---------------------------------------------------------------------------

class DeviceManager:
    """Manager for digital twin device models.

    Features:
    - Hierarchical device structure management
    - Device state machine with valid transitions
    - Sensor and actuator management
    - Property updates with validation
    - Health assessment and tracking
    - Maintenance history management

    Usage:
        mgr = DeviceManager()
        device_id = mgr.create_device("CNC-001", "CNC Machine", DeviceCategory.MACHINE)
        mgr.add_sensor(device_id, "temp-01", SensorType.TEMPERATURE, unit="°C")
        mgr.update_property(device_id, "temperature", 75.5)
        mgr.transition_state(device_id, DeviceState.RUNNING)
    """

    # Valid state transitions
    VALID_TRANSITIONS: dict[DeviceState, set[DeviceState]] = {
        DeviceState.OFFLINE: {DeviceState.STARTING, DeviceState.MAINTENANCE},
        DeviceState.STARTING: {DeviceState.IDLE, DeviceState.FAULT, DeviceState.OFFLINE},
        DeviceState.IDLE: {DeviceState.RUNNING, DeviceState.MAINTENANCE, DeviceState.SHUTDOWN},
        DeviceState.RUNNING: {DeviceState.IDLE, DeviceState.WARNING, DeviceState.FAULT, DeviceState.SHUTDOWN},
        DeviceState.WARNING: {DeviceState.RUNNING, DeviceState.FAULT, DeviceState.MAINTENANCE, DeviceState.SHUTDOWN},
        DeviceState.FAULT: {DeviceState.MAINTENANCE, DeviceState.OFFLINE},
        DeviceState.MAINTENANCE: {DeviceState.IDLE, DeviceState.OFFLINE, DeviceState.STARTING},
        DeviceState.SHUTDOWN: {DeviceState.OFFLINE, DeviceState.MAINTENANCE},
    }

    def __init__(self) -> None:
        self._devices: dict[str, DeviceModel] = {}
        self._device_counter = 0
        logger.info("DeviceManager initialized")

    def create_device(
        self,
        name: str,
        description: str = "",
        category: DeviceCategory = DeviceCategory.MACHINE,
        parent_id: str | None = None,
        manufacturer: str = "",
        model_number: str = "",
        serial_number: str = "",
        location: str = "",
        tags: dict[str, str] | None = None,
    ) -> str:
        """Create a new device.

        Args:
            name: Device name.
            description: Device description.
            category: Device category.
            parent_id: Parent device ID for hierarchy.
            manufacturer: Manufacturer name.
            model_number: Model number.
            serial_number: Serial number.
            location: Physical location.
            tags: Device tags.

        Returns:
            Device ID.
        """
        self._device_counter += 1
        device_id = f"dev_{self._device_counter:06d}"

        device = DeviceModel(
            device_id=device_id,
            name=name,
            category=category,
            parent_id=parent_id,
            manufacturer=manufacturer,
            model_number=model_number,
            serial_number=serial_number,
            location=location,
            tags=tags or {},
        )

        # Add to parent's children
        if parent_id and parent_id in self._devices:
            self._devices[parent_id].children_ids.append(device_id)

        self._devices[device_id] = device
        logger.info(f"Created device: {device_id} ({name}, {category.value})")
        return device_id

    def get_device(self, device_id: str) -> DeviceModel | None:
        """Get a device by ID."""
        return self._devices.get(device_id)

    def list_devices(
        self,
        category: DeviceCategory | None = None,
        parent_id: str | None = None,
        state: DeviceState | None = None,
        health: HealthStatus | None = None,
    ) -> list[DeviceModel]:
        """List devices with optional filters."""
        devices = list(self._devices.values())
        if category:
            devices = [d for d in devices if d.category == category]
        if parent_id:
            devices = [d for d in devices if d.parent_id == parent_id]
        if state:
            devices = [d for d in devices if d.state == state]
        if health:
            devices = [d for d in devices if d.health.status == health]
        return devices

    def transition_state(
        self,
        device_id: str,
        new_state: DeviceState,
    ) -> DeviceState:
        """Transition device to a new state.

        Args:
            device_id: Device ID.
            new_state: Target state.

        Returns:
            New state.

        Raises:
            ValueError: If transition is invalid.
        """
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        current = device.state
        if new_state not in self.VALID_TRANSITIONS.get(current, set()):
            valid = [s.value for s in self.VALID_TRANSITIONS.get(current, set())]
            raise ValueError(
                f"Invalid transition: {current.value} → {new_state.value}. "
                f"Valid: {valid}"
            )

        device.state = new_state
        device.last_update_time = time.time()
        logger.info(f"Device {device_id}: {current.value} → {new_state.value}")
        return new_state

    def add_property(
        self,
        device_id: str,
        name: str,
        value: Any = None,
        unit: str = "",
        min_value: float | None = None,
        max_value: float | None = None,
        data_type: str = "float",
    ) -> PropertySpec:
        """Add a property to a device."""
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        spec = PropertySpec(
            name=name,
            value=value,
            unit=unit,
            min_value=min_value,
            max_value=max_value,
            data_type=data_type,
        )
        device.properties[name] = spec
        device.last_update_time = time.time()
        return spec

    def update_property(self, device_id: str, name: str, value: Any) -> PropertySpec:
        """Update a device property value.

        Args:
            device_id: Device ID.
            name: Property name.
            value: New value.

        Returns:
            Updated PropertySpec.

        Raises:
            ValueError: If property not found or value out of range.
        """
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")
        if name not in device.properties:
            raise ValueError(f"Property not found: {name}")

        spec = device.properties[name]

        # Range validation
        if spec.min_value is not None and isinstance(value, (int, float)):
            if value < spec.min_value:
                raise ValueError(f"Value {value} below minimum {spec.min_value}")
        if spec.max_value is not None and isinstance(value, (int, float)):
            if value > spec.max_value:
                raise ValueError(f"Value {value} above maximum {spec.max_value}")

        spec.value = value
        device.last_update_time = time.time()
        return spec

    def add_sensor(
        self,
        device_id: str,
        sensor_id: str,
        name: str = "",
        sensor_type: SensorType = SensorType.TEMPERATURE,
        unit: str = "",
        sample_rate: float = 1.0,
        range_min: float | None = None,
        range_max: float | None = None,
    ) -> SensorDefinition:
        """Add a sensor to a device."""
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        sensor = SensorDefinition(
            sensor_id=sensor_id,
            name=name or sensor_id,
            sensor_type=sensor_type,
            unit=unit,
            sample_rate=sample_rate,
            range_min=range_min,
            range_max=range_max,
        )
        device.sensors[sensor_id] = sensor
        device.last_update_time = time.time()
        logger.info(f"Added sensor {sensor_id} to device {device_id}")
        return sensor

    def add_actuator(
        self,
        device_id: str,
        actuator_id: str,
        name: str = "",
        actuator_type: str = "",
    ) -> ActuatorDefinition:
        """Add an actuator to a device."""
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        actuator = ActuatorDefinition(
            actuator_id=actuator_id,
            name=name or actuator_id,
            actuator_type=actuator_type,
        )
        device.actuators[actuator_id] = actuator
        device.last_update_time = time.time()
        logger.info(f"Added actuator {actuator_id} to device {device_id}")
        return actuator

    def update_health(
        self,
        device_id: str,
        health_score: float,
        degradation_rate: float = 0.0,
        remaining_life_hours: float | None = None,
        factors: list[str] | None = None,
    ) -> DeviceHealth:
        """Update device health assessment.

        Args:
            device_id: Device ID.
            health_score: Health score (0-100).
            degradation_rate: Degradation rate (%/hour).
            remaining_life_hours: Estimated remaining useful life.
            factors: Contributing factors.

        Returns:
            Updated DeviceHealth.
        """
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        # Determine status from score
        if health_score >= 80:
            status = HealthStatus.HEALTHY
        elif health_score >= 50:
            status = HealthStatus.DEGRADED
        elif health_score >= 20:
            status = HealthStatus.CRITICAL
        else:
            status = HealthStatus.FAILED

        device.health = DeviceHealth(
            status=status,
            health_score=health_score,
            degradation_rate=degradation_rate,
            estimated_remaining_life_hours=remaining_life_hours,
            contributing_factors=factors or [],
            last_assessment_time=time.time(),
        )
        device.last_update_time = time.time()

        # Auto-transition state based on health
        if status == HealthStatus.CRITICAL and device.state == DeviceState.RUNNING:
            device.state = DeviceState.WARNING
        elif status == HealthStatus.FAILED:
            device.state = DeviceState.FAULT

        logger.info(f"Device {device_id} health: {status.value} ({health_score:.1f})")
        return device.health

    def add_maintenance_record(
        self,
        device_id: str,
        maintenance_type: MaintenanceType = MaintenanceType.PREVENTIVE,
        description: str = "",
        performed_by: str = "",
        parts_replaced: list[str] | None = None,
        cost: float = 0.0,
    ) -> MaintenanceRecord:
        """Add a maintenance record to a device."""
        device = self._devices.get(device_id)
        if not device:
            raise ValueError(f"Device not found: {device_id}")

        record_id = f"maint_{len(device.maintenance_history) + 1:04d}"
        record = MaintenanceRecord(
            record_id=record_id,
            maintenance_type=maintenance_type,
            description=description,
            performed_by=performed_by,
            parts_replaced=parts_replaced or [],
            cost=cost,
            end_time=time.time(),
        )
        device.maintenance_history.append(record)
        device.last_update_time = time.time()

        # Improve health after maintenance
        if device.health.health_score < 80:
            improvement = 20.0 if maintenance_type == MaintenanceType.CORRECTIVE else 10.0
            device.health.health_score = min(100.0, device.health.health_score + improvement)
            if device.health.health_score >= 80:
                device.health.status = HealthStatus.HEALTHY

        logger.info(f"Added maintenance record to {device_id}: {maintenance_type.value}")
        return record

    def get_children(self, device_id: str) -> list[DeviceModel]:
        """Get child devices."""
        device = self._devices.get(device_id)
        if not device:
            return []
        return [self._devices[cid] for cid in device.children_ids if cid in self._devices]

    def get_hierarchy(self, device_id: str) -> dict[str, Any]:
        """Get device hierarchy tree.

        Returns:
            Nested dictionary representing the device hierarchy.
        """
        device = self._devices.get(device_id)
        if not device:
            return {}

        result: dict[str, Any] = {
            "device_id": device.device_id,
            "name": device.name,
            "category": device.category.value,
            "state": device.state.value,
            "health": device.health.status.value,
            "children": [],
        }

        for child_id in device.children_ids:
            result["children"].append(self.get_hierarchy(child_id))

        return result

    def delete_device(self, device_id: str) -> bool:
        """Delete a device and remove from parent's children."""
        device = self._devices.get(device_id)
        if not device:
            return False

        # Remove from parent
        if device.parent_id and device.parent_id in self._devices:
            parent = self._devices[device.parent_id]
            if device_id in parent.children_ids:
                parent.children_ids.remove(device_id)

        del self._devices[device_id]
        logger.info(f"Deleted device: {device_id}")
        return True

    @property
    def device_count(self) -> int:
        return len(self._devices)
