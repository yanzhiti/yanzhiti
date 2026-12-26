# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
State Synchronization for Digital Twin.

Provides real-time state synchronization between physical devices
and their digital twins with:
- State snapshot management
- Change detection and delta computation
- Synchronization policies (real-time, periodic, on-change)
- Conflict resolution for concurrent updates
- State history and rollback

References:
- ISO 23247: Digital Twin Framework for Manufacturing
- OPC UA PubSub State Synchronization
- MQTT Sparkplug B Specification
"""

from __future__ import annotations

import hashlib
import time
from enum import StrEnum
from typing import Any

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

class SyncPolicy(StrEnum):
    """State synchronization policy."""
    REALTIME = "realtime"       # Immediate sync on every change
    PERIODIC = "periodic"       # Sync at fixed intervals
    ON_CHANGE = "on_change"     # Sync only when value changes beyond threshold
    MANUAL = "manual"           # Manual sync trigger


class SyncDirection(StrEnum):
    """Direction of synchronization."""
    PHYSICAL_TO_DIGITAL = "physical_to_digital"
    DIGITAL_TO_PHYSICAL = "digital_to_physical"
    BIDIRECTIONAL = "bidirectional"


class SyncStatus(StrEnum):
    """Synchronization status."""
    IN_SYNC = "in_sync"
    OUT_OF_SYNC = "out_of_sync"
    SYNCING = "syncing"
    ERROR = "error"
    DISCONNECTED = "disconnected"


class ConflictResolution(StrEnum):
    """Conflict resolution strategy."""
    LAST_WRITE_WINS = "last_write_wins"
    PHYSICAL_WINS = "physical_wins"
    DIGITAL_WINS = "digital_wins"
    MERGE = "merge"
    MANUAL = "manual"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class StateSnapshot(BaseModel):
    """A snapshot of device state at a point in time."""
    snapshot_id: str = ""
    device_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    properties: dict[str, Any] = Field(default_factory=dict)
    checksum: str = ""
    source: str = "physical"  # physical or digital
    sequence_number: int = 0


class StateDelta(BaseModel):
    """Delta between two state snapshots."""
    device_id: str = ""
    from_timestamp: float = 0.0
    to_timestamp: float = 0.0
    changed_properties: dict[str, Any] = Field(default_factory=dict)  # key -> new_value
    removed_properties: list[str] = Field(default_factory=list)
    added_properties: dict[str, Any] = Field(default_factory=dict)
    delta_count: int = 0


class SyncConfig(BaseModel):
    """Configuration for state synchronization."""
    device_id: str = ""
    policy: SyncPolicy = SyncPolicy.PERIODIC
    direction: SyncDirection = SyncDirection.PHYSICAL_TO_DIGITAL
    interval_seconds: float = 1.0
    change_threshold: float = 0.01  # Minimum change to trigger sync
    conflict_resolution: ConflictResolution = ConflictResolution.LAST_WRITE_WINS
    max_history_size: int = 1000
    enable_compression: bool = False


class SyncEvent(BaseModel):
    """A synchronization event."""
    event_id: str = ""
    device_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    direction: SyncDirection = SyncDirection.PHYSICAL_TO_DIGITAL
    properties_synced: int = 0
    conflicts_detected: int = 0
    conflicts_resolved: int = 0
    latency_ms: float = 0.0
    error: str = ""


class SyncState(BaseModel):
    """Current synchronization state for a device."""
    device_id: str = ""
    status: SyncStatus = SyncStatus.DISCONNECTED
    last_sync_time: float | None = None
    last_snapshot_id: str = ""
    sequence_number: int = 0
    total_syncs: int = 0
    total_conflicts: int = 0
    avg_latency_ms: float = 0.0
    config: SyncConfig = Field(default_factory=lambda: SyncConfig())


# ---------------------------------------------------------------------------
# State Synchronizer
# ---------------------------------------------------------------------------

class StateSynchronizer:
    """State synchronization engine for digital twins.

    Features:
    - Multiple sync policies (realtime, periodic, on-change, manual)
    - Bidirectional synchronization
    - Change detection with configurable thresholds
    - Conflict resolution strategies
    - State history with rollback
    - Delta computation for efficient sync

    Usage:
        sync = StateSynchronizer()
        sync.register_device("dev-001", SyncConfig(policy=SyncPolicy.ON_CHANGE))
        sync.update_physical_state("dev-001", {"temperature": 75.5, "rpm": 3200})
        sync.update_digital_state("dev-001", {"temperature": 75.5, "rpm": 3200})
        status = sync.get_sync_state("dev-001")
    """

    def __init__(self) -> None:
        self._physical_states: dict[str, dict[str, Any]] = {}
        self._digital_states: dict[str, dict[str, Any]] = {}
        self._configs: dict[str, SyncConfig] = {}
        self._sync_states: dict[str, SyncState] = {}
        self._history: dict[str, list[StateSnapshot]] = {}
        self._events: list[SyncEvent] = []
        self._snapshot_counter = 0
        self._event_counter = 0
        logger.info("StateSynchronizer initialized")

    def register_device(
        self,
        device_id: str,
        config: SyncConfig | None = None,
    ) -> SyncState:
        """Register a device for synchronization.

        Args:
            device_id: Device ID.
            config: Sync configuration.

        Returns:
            SyncState.
        """
        cfg = config or SyncConfig(device_id=device_id)
        cfg.device_id = device_id

        self._configs[device_id] = cfg
        self._physical_states[device_id] = {}
        self._digital_states[device_id] = {}
        self._history[device_id] = []

        state = SyncState(
            device_id=device_id,
            status=SyncStatus.IN_SYNC,
            config=cfg,
        )
        self._sync_states[device_id] = state
        logger.info(f"Registered device for sync: {device_id} (policy={cfg.policy.value})")
        return state

    def update_physical_state(
        self,
        device_id: str,
        properties: dict[str, Any],
    ) -> SyncEvent:
        """Update the physical device state.

        Args:
            device_id: Device ID.
            properties: Updated property values.

        Returns:
            SyncEvent.
        """
        if device_id not in self._configs:
            raise ValueError(f"Device not registered: {device_id}")

        start_time = time.time()
        self._physical_states[device_id].update(properties)

        # Apply sync policy
        event = self._apply_sync(device_id, SyncDirection.PHYSICAL_TO_DIGITAL, start_time)
        return event

    def update_digital_state(
        self,
        device_id: str,
        properties: dict[str, Any],
    ) -> SyncEvent:
        """Update the digital twin state.

        Args:
            device_id: Device ID.
            properties: Updated property values.

        Returns:
            SyncEvent.
        """
        if device_id not in self._configs:
            raise ValueError(f"Device not registered: {device_id}")

        start_time = time.time()
        self._digital_states[device_id].update(properties)

        # Apply sync policy
        event = self._apply_sync(device_id, SyncDirection.DIGITAL_TO_PHYSICAL, start_time)
        return event

    def force_sync(self, device_id: str) -> SyncEvent:
        """Force immediate synchronization.

        Args:
            device_id: Device ID.

        Returns:
            SyncEvent.
        """
        if device_id not in self._configs:
            raise ValueError(f"Device not registered: {device_id}")

        start_time = time.time()
        config = self._configs[device_id]

        if config.direction == SyncDirection.PHYSICAL_TO_DIGITAL:
            self._digital_states[device_id].update(self._physical_states[device_id])
        elif config.direction == SyncDirection.DIGITAL_TO_PHYSICAL:
            self._physical_states[device_id].update(self._digital_states[device_id])
        else:  # BIDIRECTIONAL
            self._resolve_bidirectional(device_id)

        latency = (time.time() - start_time) * 1000
        event = self._create_event(
            device_id, config.direction, len(self._physical_states[device_id]),
            0, 0, latency,
        )

        # Update state
        sync_state = self._sync_states[device_id]
        sync_state.status = SyncStatus.IN_SYNC
        sync_state.last_sync_time = time.time()
        sync_state.total_syncs += 1

        # Save snapshot
        self._save_snapshot(device_id)

        return event

    def get_sync_state(self, device_id: str) -> SyncState | None:
        """Get synchronization state for a device."""
        return self._sync_states.get(device_id)

    def get_deltas(
        self,
        device_id: str,
        from_timestamp: float | None = None,
        to_timestamp: float | None = None,
    ) -> list[StateDelta]:
        """Get state deltas for a device.

        Args:
            device_id: Device ID.
            from_timestamp: Start timestamp.
            to_timestamp: End timestamp.

        Returns:
            List of StateDelta.
        """
        history = self._history.get(device_id, [])
        if len(history) < 2:
            return []

        # Filter by time
        if from_timestamp:
            history = [s for s in history if s.timestamp >= from_timestamp]
        if to_timestamp:
            history = [s for s in history if s.timestamp <= to_timestamp]

        deltas: list[StateDelta] = []
        for i in range(1, len(history)):
            prev = history[i - 1]
            curr = history[i]

            changed: dict[str, Any] = {}
            removed: list[str] = []
            added: dict[str, Any] = {}

            for key, value in curr.properties.items():
                if key not in prev.properties:
                    added[key] = value
                elif prev.properties[key] != value:
                    changed[key] = value

            for key in prev.properties:
                if key not in curr.properties:
                    removed.append(key)

            if changed or removed or added:
                deltas.append(StateDelta(
                    device_id=device_id,
                    from_timestamp=prev.timestamp,
                    to_timestamp=curr.timestamp,
                    changed_properties=changed,
                    removed_properties=removed,
                    added_properties=added,
                    delta_count=len(changed) + len(removed) + len(added),
                ))

        return deltas

    def get_history(
        self,
        device_id: str,
        limit: int = 100,
    ) -> list[StateSnapshot]:
        """Get state history for a device."""
        history = self._history.get(device_id, [])
        return history[-limit:]

    def rollback(
        self,
        device_id: str,
        snapshot_id: str,
    ) -> bool:
        """Rollback to a previous state snapshot.

        Args:
            device_id: Device ID.
            snapshot_id: Snapshot ID to rollback to.

        Returns:
            True if rollback succeeded.
        """
        history = self._history.get(device_id, [])
        target = None
        for snapshot in history:
            if snapshot.snapshot_id == snapshot_id:
                target = snapshot
                break

        if not target:
            logger.error(f"Snapshot not found: {snapshot_id}")
            return False

        # Apply snapshot
        self._digital_states[device_id] = dict(target.properties)
        self._physical_states[device_id] = dict(target.properties)

        sync_state = self._sync_states.get(device_id)
        if sync_state:
            sync_state.status = SyncStatus.IN_SYNC
            sync_state.last_sync_time = time.time()

        logger.info(f"Rolled back device {device_id} to snapshot {snapshot_id}")
        return True

    def unregister_device(self, device_id: str) -> bool:
        """Unregister a device from synchronization."""
        if device_id not in self._configs:
            return False

        del self._configs[device_id]
        del self._physical_states[device_id]
        del self._digital_states[device_id]
        del self._sync_states[device_id]
        del self._history[device_id]

        logger.info(f"Unregistered device from sync: {device_id}")
        return True

    @property
    def device_count(self) -> int:
        return len(self._configs)

    # -----------------------------------------------------------------------
    # Internal helpers
    # -----------------------------------------------------------------------

    def _apply_sync(
        self,
        device_id: str,
        direction: SyncDirection,
        start_time: float,
    ) -> SyncEvent:
        """Apply synchronization based on policy."""
        config = self._configs[device_id]
        sync_state = self._sync_states[device_id]
        conflicts = 0
        resolved = 0

        if config.policy == SyncPolicy.REALTIME:
            # Immediate sync
            if direction == SyncDirection.PHYSICAL_TO_DIGITAL:
                self._digital_states[device_id].update(self._physical_states[device_id])
            else:
                self._physical_states[device_id].update(self._digital_states[device_id])
            sync_state.status = SyncStatus.IN_SYNC

        elif config.policy == SyncPolicy.ON_CHANGE:
            # Check for changes
            physical = self._physical_states[device_id]
            digital = self._digital_states[device_id]
            has_changes = self._detect_changes(physical, digital, config.change_threshold)

            if has_changes:
                if direction == SyncDirection.PHYSICAL_TO_DIGITAL:
                    self._digital_states[device_id].update(physical)
                else:
                    self._physical_states[device_id].update(digital)
                sync_state.status = SyncStatus.IN_SYNC
            else:
                sync_state.status = SyncStatus.IN_SYNC

        elif config.policy == SyncPolicy.PERIODIC:
            sync_state.status = SyncStatus.OUT_OF_SYNC

        elif config.policy == SyncPolicy.MANUAL:
            sync_state.status = SyncStatus.OUT_OF_SYNC

        latency = (time.time() - start_time) * 1000
        props_count = len(self._physical_states[device_id])

        event = self._create_event(
            device_id, direction, props_count, conflicts, resolved, latency,
        )

        # Update sync state
        sync_state.last_sync_time = time.time()
        sync_state.total_syncs += 1
        sync_state.avg_latency_ms = (
            (sync_state.avg_latency_ms * (sync_state.total_syncs - 1) + latency)
            / sync_state.total_syncs
        )

        # Save snapshot
        self._save_snapshot(device_id)

        return event

    def _detect_changes(
        self,
        state1: dict[str, Any],
        state2: dict[str, Any],
        threshold: float,
    ) -> bool:
        """Detect if states differ beyond threshold."""
        for key in state1:
            if key not in state2:
                return True
            v1, v2 = state1[key], state2[key]
            if isinstance(v1, (int, float)) and isinstance(v2, (int, float)):
                if abs(v1 - v2) > threshold:
                    return True
            elif v1 != v2:
                return True
        for key in state2:
            if key not in state1:
                return True
        return False

    def _resolve_bidirectional(self, device_id: str) -> int:
        """Resolve bidirectional conflicts.

        Returns:
            Number of conflicts resolved.
        """
        config = self._configs[device_id]
        physical = self._physical_states[device_id]
        digital = self._digital_states[device_id]
        conflicts = 0

        for key in set(physical) | set(digital):
            if key in physical and key in digital:
                if physical[key] != digital[key]:
                    conflicts += 1
                    if config.conflict_resolution == ConflictResolution.PHYSICAL_WINS:
                        digital[key] = physical[key]
                    elif config.conflict_resolution == ConflictResolution.DIGITAL_WINS:
                        physical[key] = digital[key]
                    elif config.conflict_resolution == ConflictResolution.LAST_WRITE_WINS:
                        # In mock, prefer physical
                        digital[key] = physical[key]
            elif key in physical:
                digital[key] = physical[key]
            elif key in digital:
                physical[key] = digital[key]

        return conflicts

    def _save_snapshot(self, device_id: str) -> None:
        """Save a state snapshot."""
        config = self._configs[device_id]
        sync_state = self._sync_states[device_id]

        self._snapshot_counter += 1
        sync_state.sequence_number += 1

        properties = dict(self._digital_states[device_id])
        checksum = hashlib.sha256(
            str(sorted(properties.items())).encode()
        ).hexdigest()[:16]

        snapshot = StateSnapshot(
            snapshot_id=f"snap_{self._snapshot_counter:08d}",
            device_id=device_id,
            timestamp=time.time(),
            properties=properties,
            checksum=checksum,
            source="digital",
            sequence_number=sync_state.sequence_number,
        )

        history = self._history[device_id]
        history.append(snapshot)

        # Trim history
        max_size = config.max_history_size
        if len(history) > max_size:
            self._history[device_id] = history[-max_size:]

        sync_state.last_snapshot_id = snapshot.snapshot_id

    def _create_event(
        self,
        device_id: str,
        direction: SyncDirection,
        properties_synced: int,
        conflicts_detected: int,
        conflicts_resolved: int,
        latency_ms: float,
    ) -> SyncEvent:
        """Create a sync event."""
        self._event_counter += 1
        event = SyncEvent(
            event_id=f"sync_{self._event_counter:08d}",
            device_id=device_id,
            direction=direction,
            properties_synced=properties_synced,
            conflicts_detected=conflicts_detected,
            conflicts_resolved=conflicts_resolved,
            latency_ms=latency_ms,
        )
        self._events.append(event)
        return event
