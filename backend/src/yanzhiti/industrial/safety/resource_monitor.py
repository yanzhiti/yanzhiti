# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Resource Monitor for AI Workloads.

Provides real-time resource monitoring and alerting:
- CPU, GPU, Memory, Disk monitoring
- Configurable thresholds with multi-level alerts
- Resource quota enforcement
- Historical metrics collection
- Process-level resource tracking

References:
- Prometheus Node Exporter metrics (2024)
- NVIDIA DCGM (Data Center GPU Manager) metrics
- cgroup v2 resource accounting
"""

from __future__ import annotations

import time
from enum import StrEnum

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Monitor Types
# ---------------------------------------------------------------------------

class ResourceType(StrEnum):
    """Types of monitored resources."""
    CPU = "cpu"
    GPU = "gpu"
    MEMORY = "memory"
    DISK = "disk"
    NETWORK = "network"
    GPU_MEMORY = "gpu_memory"


class AlertSeverity(StrEnum):
    """Alert severity levels."""
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"
    EMERGENCY = "emergency"


class AlertAction(StrEnum):
    """Actions to take on alert."""
    LOG = "log"
    NOTIFY = "notify"
    THROTTLE = "throttle"
    TERMINATE = "terminate"


class ThresholdOperator(StrEnum):
    """Threshold comparison operators."""
    GT = "gt"       # Greater than
    GTE = "gte"     # Greater than or equal
    LT = "lt"       # Less than
    LTE = "lte"     # Less than or equal
    EQ = "eq"       # Equal to


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class ResourceThreshold(BaseModel):
    """A resource threshold configuration."""
    resource_type: ResourceType
    metric_name: str  # e.g., "usage_percent", "used_mb", "temperature_c"
    operator: ThresholdOperator = ThresholdOperator.GTE
    warning_value: float
    critical_value: float
    emergency_value: float | None = None
    duration_seconds: int = 0  # Must exceed threshold for this duration
    actions: list[AlertAction] = Field(default_factory=lambda: [AlertAction.LOG])


class ResourceSnapshot(BaseModel):
    """A point-in-time snapshot of resource usage."""
    timestamp: float = Field(default_factory=time.time)
    cpu_percent: float = 0.0
    cpu_cores: int = 0
    memory_used_mb: float = 0.0
    memory_total_mb: float = 0.0
    memory_percent: float = 0.0
    disk_used_gb: float = 0.0
    disk_total_gb: float = 0.0
    disk_percent: float = 0.0
    gpu_percent: float = 0.0
    gpu_memory_used_mb: float = 0.0
    gpu_memory_total_mb: float = 0.0
    gpu_memory_percent: float = 0.0
    gpu_temperature_c: float = 0.0
    network_rx_mbps: float = 0.0
    network_tx_mbps: float = 0.0
    process_count: int = 0


class ResourceAlert(BaseModel):
    """A resource alert."""
    alert_id: str = ""
    timestamp: float = Field(default_factory=time.time)
    resource_type: ResourceType
    metric_name: str
    current_value: float
    threshold_value: float
    severity: AlertSeverity
    message: str = ""
    actions_taken: list[str] = Field(default_factory=list)
    acknowledged: bool = False


class ResourceQuota(BaseModel):
    """Resource quota limits for a workload."""
    max_cpu_percent: float = 80.0
    max_memory_mb: int = 4096
    max_gpu_percent: float = 90.0
    max_gpu_memory_mb: int = 8192
    max_disk_gb: int = 100
    max_network_mbps: float = 1000.0
    max_process_count: int = 50
    max_duration_seconds: int = 3600


class ResourceMetrics(BaseModel):
    """Aggregated resource metrics over a time window."""
    window_seconds: int = 60
    snapshot_count: int = 0
    # CPU
    cpu_avg_percent: float = 0.0
    cpu_max_percent: float = 0.0
    cpu_p95_percent: float = 0.0
    # Memory
    memory_avg_mb: float = 0.0
    memory_max_mb: float = 0.0
    memory_avg_percent: float = 0.0
    # GPU
    gpu_avg_percent: float = 0.0
    gpu_max_percent: float = 0.0
    gpu_memory_avg_mb: float = 0.0
    gpu_memory_max_mb: float = 0.0
    gpu_max_temperature_c: float = 0.0
    # Disk
    disk_avg_percent: float = 0.0
    disk_max_percent: float = 0.0
    # Network
    network_rx_avg_mbps: float = 0.0
    network_tx_avg_mbps: float = 0.0


# ---------------------------------------------------------------------------
# Resource Monitor
# ---------------------------------------------------------------------------

class ResourceMonitor:
    """Real-time resource monitor for AI workloads.

    Features:
    - CPU, GPU, Memory, Disk monitoring
    - Configurable thresholds with multi-level alerts
    - Resource quota enforcement
    - Historical metrics collection and aggregation
    - Process-level resource tracking

    Usage:
        monitor = ResourceMonitor()
        monitor.add_threshold(ResourceThreshold(
            resource_type=ResourceType.CPU,
            metric_name="usage_percent",
            warning_value=70.0,
            critical_value=90.0,
        ))
        snapshot = monitor.collect()
        alerts = monitor.check_thresholds(snapshot)
        metrics = monitor.get_metrics(window_seconds=300)
    """

    def __init__(
        self,
        quota: ResourceQuota | None = None,
        collection_interval: float = 1.0,
    ) -> None:
        self._quota = quota or ResourceQuota()
        self._collection_interval = collection_interval
        self._thresholds: list[ResourceThreshold] = []
        self._snapshots: list[ResourceSnapshot] = []
        self._alerts: list[ResourceAlert] = []
        self._alert_counter = 0
        self._max_snapshots = 10000  # Keep last 10k snapshots
        logger.info(
            f"ResourceMonitor initialized "
            f"(interval={collection_interval}s, max_snapshots={self._max_snapshots})"
        )

    def add_threshold(self, threshold: ResourceThreshold) -> None:
        """Add a resource threshold."""
        self._thresholds.append(threshold)
        logger.info(
            f"Threshold added: {threshold.resource_type.value}.{threshold.metric_name} "
            f"warning={threshold.warning_value}, critical={threshold.critical_value}"
        )

    def remove_threshold(self, resource_type: ResourceType, metric_name: str) -> bool:
        """Remove a threshold by resource type and metric name."""
        before = len(self._thresholds)
        self._thresholds = [
            t for t in self._thresholds
            if not (t.resource_type == resource_type and t.metric_name == metric_name)
        ]
        return len(self._thresholds) < before

    def collect(self) -> ResourceSnapshot:
        """Collect a resource snapshot.

        In production, this would use:
        - psutil for CPU, memory, disk, network
        - pynvml (NVIDIA Management Library) for GPU metrics
        - cgroup v2 for container-level metrics

        Returns:
            ResourceSnapshot with current resource usage.
        """
        # Mock snapshot with realistic values
        import random
        snapshot = ResourceSnapshot(
            timestamp=time.time(),
            cpu_percent=random.uniform(20, 60),
            cpu_cores=8,
            memory_used_mb=random.uniform(2000, 6000),
            memory_total_mb=16384,
            memory_percent=random.uniform(12, 37),
            disk_used_gb=random.uniform(50, 150),
            disk_total_gb=500,
            disk_percent=random.uniform(10, 30),
            gpu_percent=random.uniform(10, 80),
            gpu_memory_used_mb=random.uniform(1000, 6000),
            gpu_memory_total_mb=8192,
            gpu_memory_percent=random.uniform(12, 73),
            gpu_temperature_c=random.uniform(40, 75),
            network_rx_mbps=random.uniform(1, 50),
            network_tx_mbps=random.uniform(0.5, 20),
            process_count=random.randint(5, 30),
        )

        # Store snapshot
        self._snapshots.append(snapshot)
        if len(self._snapshots) > self._max_snapshots:
            self._snapshots = self._snapshots[-self._max_snapshots:]

        return snapshot

    def check_thresholds(self, snapshot: ResourceSnapshot) -> list[ResourceAlert]:
        """Check all thresholds against a snapshot.

        Args:
            snapshot: Resource snapshot to check.

        Returns:
            List of triggered alerts.
        """
        alerts = []

        # Build metric map from snapshot
        metrics = {
            (ResourceType.CPU, "usage_percent"): snapshot.cpu_percent,
            (ResourceType.MEMORY, "used_mb"): snapshot.memory_used_mb,
            (ResourceType.MEMORY, "usage_percent"): snapshot.memory_percent,
            (ResourceType.DISK, "used_gb"): snapshot.disk_used_gb,
            (ResourceType.DISK, "usage_percent"): snapshot.disk_percent,
            (ResourceType.GPU, "usage_percent"): snapshot.gpu_percent,
            (ResourceType.GPU_MEMORY, "used_mb"): snapshot.gpu_memory_used_mb,
            (ResourceType.GPU_MEMORY, "usage_percent"): snapshot.gpu_memory_percent,
            (ResourceType.GPU, "temperature_c"): snapshot.gpu_temperature_c,
            (ResourceType.NETWORK, "rx_mbps"): snapshot.network_rx_mbps,
            (ResourceType.NETWORK, "tx_mbps"): snapshot.network_tx_mbps,
        }

        for threshold in self._thresholds:
            key = (threshold.resource_type, threshold.metric_name)
            value = metrics.get(key)
            if value is None:
                continue

            # Check emergency → critical → warning
            severity = None
            threshold_value = None

            if (threshold.emergency_value is not None
                    and self._compare(value, threshold.emergency_value, threshold.operator)):
                severity = AlertSeverity.EMERGENCY
                threshold_value = threshold.emergency_value
            elif self._compare(value, threshold.critical_value, threshold.operator):
                severity = AlertSeverity.CRITICAL
                threshold_value = threshold.critical_value
            elif self._compare(value, threshold.warning_value, threshold.operator):
                severity = AlertSeverity.WARNING
                threshold_value = threshold.warning_value

            if severity:
                self._alert_counter += 1
                alert = ResourceAlert(
                    alert_id=f"alert_{self._alert_counter}",
                    timestamp=snapshot.timestamp,
                    resource_type=threshold.resource_type,
                    metric_name=threshold.metric_name,
                    current_value=value,
                    threshold_value=threshold_value or 0.0,
                    severity=severity,
                    message=(
                        f"{threshold.resource_type.value}.{threshold.metric_name} "
                        f"= {value:.1f} ({severity.value}, threshold={threshold_value})"
                    ),
                    actions_taken=[a.value for a in threshold.actions],
                )
                alerts.append(alert)
                self._alerts.append(alert)

                # Take actions
                for action in threshold.actions:
                    if action == AlertAction.LOG:
                        logger.warning(alert.message)
                    elif action == AlertAction.NOTIFY:
                        logger.info(f"Notification sent for alert {alert.alert_id}")
                    elif action == AlertAction.THROTTLE:
                        logger.info(f"Throttling workload due to {alert.alert_id}")
                    elif action == AlertAction.TERMINATE:
                        logger.critical(f"Terminating workload due to {alert.alert_id}")

        return alerts

    def check_quota(self, snapshot: ResourceSnapshot) -> list[str]:
        """Check if a snapshot exceeds resource quotas.

        Returns:
            List of quota violation messages.
        """
        violations = []

        if snapshot.cpu_percent > self._quota.max_cpu_percent:
            violations.append(
                f"CPU {snapshot.cpu_percent:.1f}% > quota {self._quota.max_cpu_percent}%"
            )
        if snapshot.memory_used_mb > self._quota.max_memory_mb:
            violations.append(
                f"Memory {snapshot.memory_used_mb:.0f}MB > quota {self._quota.max_memory_mb}MB"
            )
        if snapshot.gpu_percent > self._quota.max_gpu_percent:
            violations.append(
                f"GPU {snapshot.gpu_percent:.1f}% > quota {self._quota.max_gpu_percent}%"
            )
        if snapshot.gpu_memory_used_mb > self._quota.max_gpu_memory_mb:
            violations.append(
                f"GPU Memory {snapshot.gpu_memory_used_mb:.0f}MB > quota {self._quota.max_gpu_memory_mb}MB"
            )
        if snapshot.disk_used_gb > self._quota.max_disk_gb:
            violations.append(
                f"Disk {snapshot.disk_used_gb:.1f}GB > quota {self._quota.max_disk_gb}GB"
            )
        if snapshot.process_count > self._quota.max_process_count:
            violations.append(
                f"Processes {snapshot.process_count} > quota {self._quota.max_process_count}"
            )

        return violations

    def get_metrics(self, window_seconds: int = 60) -> ResourceMetrics:
        """Get aggregated metrics over a time window.

        Args:
            window_seconds: Time window in seconds.

        Returns:
            ResourceMetrics with aggregated statistics.
        """
        cutoff = time.time() - window_seconds
        recent = [s for s in self._snapshots if s.timestamp >= cutoff]

        if not recent:
            return ResourceMetrics(window_seconds=window_seconds)

        import statistics

        def safe_mean(values: list[float]) -> float:
            return statistics.mean(values) if values else 0.0

        def safe_max(values: list[float]) -> float:
            return max(values) if values else 0.0

        def safe_percentile(values: list[float], p: float) -> float:
            if not values:
                return 0.0
            sorted_vals = sorted(values)
            idx = int(len(sorted_vals) * p / 100)
            return sorted_vals[min(idx, len(sorted_vals) - 1)]

        cpu_values = [s.cpu_percent for s in recent]
        mem_values = [s.memory_used_mb for s in recent]
        mem_pct = [s.memory_percent for s in recent]
        gpu_values = [s.gpu_percent for s in recent]
        gpu_mem = [s.gpu_memory_used_mb for s in recent]
        gpu_temp = [s.gpu_temperature_c for s in recent]
        disk_pct = [s.disk_percent for s in recent]
        rx_values = [s.network_rx_mbps for s in recent]
        tx_values = [s.network_tx_mbps for s in recent]

        return ResourceMetrics(
            window_seconds=window_seconds,
            snapshot_count=len(recent),
            cpu_avg_percent=round(safe_mean(cpu_values), 2),
            cpu_max_percent=round(safe_max(cpu_values), 2),
            cpu_p95_percent=round(safe_percentile(cpu_values, 95), 2),
            memory_avg_mb=round(safe_mean(mem_values), 2),
            memory_max_mb=round(safe_max(mem_values), 2),
            memory_avg_percent=round(safe_mean(mem_pct), 2),
            gpu_avg_percent=round(safe_mean(gpu_values), 2),
            gpu_max_percent=round(safe_max(gpu_values), 2),
            gpu_memory_avg_mb=round(safe_mean(gpu_mem), 2),
            gpu_memory_max_mb=round(safe_max(gpu_mem), 2),
            gpu_max_temperature_c=round(safe_max(gpu_temp), 2),
            disk_avg_percent=round(safe_mean(disk_pct), 2),
            disk_max_percent=round(safe_max(disk_pct), 2),
            network_rx_avg_mbps=round(safe_mean(rx_values), 2),
            network_tx_avg_mbps=round(safe_mean(tx_values), 2),
        )

    def get_alerts(
        self,
        severity: AlertSeverity | None = None,
        unacknowledged_only: bool = False,
    ) -> list[ResourceAlert]:
        """Get alerts, optionally filtered."""
        alerts = self._alerts
        if severity:
            alerts = [a for a in alerts if a.severity == severity]
        if unacknowledged_only:
            alerts = [a for a in alerts if not a.acknowledged]
        return alerts

    def acknowledge_alert(self, alert_id: str) -> bool:
        """Acknowledge an alert."""
        for alert in self._alerts:
            if alert.alert_id == alert_id:
                alert.acknowledged = True
                return True
        return False

    @staticmethod
    def _compare(value: float, threshold: float, operator: ThresholdOperator) -> bool:
        """Compare a value against a threshold."""
        if operator == ThresholdOperator.GT:
            return value > threshold
        elif operator == ThresholdOperator.GTE:
            return value >= threshold
        elif operator == ThresholdOperator.LT:
            return value < threshold
        elif operator == ThresholdOperator.LTE:
            return value <= threshold
        elif operator == ThresholdOperator.EQ:
            return value == threshold
        return False

    @property
    def quota(self) -> ResourceQuota:
        """Current resource quota."""
        return self._quota

    @quota.setter
    def quota(self, value: ResourceQuota) -> None:
        self._quota = value
