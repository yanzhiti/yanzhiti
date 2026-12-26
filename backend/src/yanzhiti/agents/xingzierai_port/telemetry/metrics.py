# -*- coding: utf-8 -*-
"""src.yanzhiti.agents.xingzierai_port Metrics - Prometheus Metrics Integration."""

import logging
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from threading import Lock

logger = logging.getLogger(__name__)

try:
    from prometheus_client import Counter, Gauge, Histogram, Summary, CollectorRegistry, push_to_gateway
    PROMETHEUS_AVAILABLE = True
except ImportError:
    PROMETHEUS_AVAILABLE = False


@dataclass
class MetricsConfig:
    """Configuration for metrics collection."""
    service_name: str = "xingzierai"
    enable_prometheus: bool = True
    enable_pushgateway: bool = False
    pushgateway_url: str = os.getenv("PUSHGATEWAY_URL", "http://localhost:9091")
    push_interval: int = 10
    namespace: str = "xingzierai"


class MetricsCollector:
    """Metrics collector for src.yanzhiti.agents.xingzierai_port.
    
    Provides:
    - Agent metrics (requests, errors, latency)
    - Tool metrics (executions, errors, duration)
    - LLM metrics (tokens, requests, errors)
    - System metrics (active agents, queued tasks)
    """
    
    _instance: Optional["MetricsCollector"] = None
    
    def __new__(cls, config: Optional[MetricsConfig] = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self, config: Optional[MetricsConfig] = None):
        if self._initialized:
            return
        
        self.config = config or MetricsConfig()
        self._registry = CollectorRegistry() if PROMETHEUS_AVAILABLE else None
        self._metrics: Dict[str, Any] = {}
        self._counters: Dict[str, int] = defaultdict(int)
        self._gauges: Dict[str, float] = {}
        self._histograms: Dict[str, List[float]] = defaultdict(list)
        self._lock = Lock()
        
        if PROMETHEUS_AVAILABLE and self.config.enable_prometheus:
            self._init_prometheus_metrics()
        
        self._initialized = True
        logger.info("MetricsCollector initialized")
    
    def _init_prometheus_metrics(self) -> None:
        """Initialize Prometheus metrics."""
        if not self._registry:
            return
        
        self._metrics["agent_requests"] = Counter(
            "agent_requests_total",
            "Total agent requests",
            ["agent_name", "status"],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["agent_errors"] = Counter(
            "agent_errors_total",
            "Total agent errors",
            ["agent_name", "error_type"],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["agent_latency"] = Histogram(
            "agent_latency_seconds",
            "Agent request latency",
            ["agent_name"],
            buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["tool_executions"] = Counter(
            "tool_executions_total",
            "Total tool executions",
            ["tool_name", "status"],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["tool_duration"] = Histogram(
            "tool_duration_seconds",
            "Tool execution duration",
            ["tool_name"],
            buckets=[0.01, 0.05, 0.1, 0.5, 1.0, 5.0, 10.0],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["llm_requests"] = Counter(
            "llm_requests_total",
            "Total LLM requests",
            ["provider", "model", "status"],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["llm_tokens"] = Counter(
            "llm_tokens_total",
            "Total LLM tokens used",
            ["provider", "model", "token_type"],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["llm_latency"] = Histogram(
            "llm_latency_seconds",
            "LLM request latency",
            ["provider", "model"],
            buckets=[0.1, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0],
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["active_agents"] = Gauge(
            "active_agents",
            "Number of active agents",
            namespace=self.config.namespace,
            registry=self._registry,
        )
        
        self._metrics["queued_tasks"] = Gauge(
            "queued_tasks",
            "Number of queued tasks",
            namespace=self.config.namespace,
            registry=self._registry,
        )
    
    def record_agent_request(
        self,
        agent_name: str,
        status: str = "success",
    ) -> None:
        """Record an agent request."""
        self._counters[f"agent_{agent_name}_{status}"] += 1
        
        if PROMETHEUS_AVAILABLE and "agent_requests" in self._metrics:
            self._metrics["agent_requests"].labels(
                agent_name=agent_name,
                status=status,
            ).inc()
    
    def record_agent_error(
        self,
        agent_name: str,
        error_type: str = "unknown",
    ) -> None:
        """Record an agent error."""
        self._counters[f"agent_error_{agent_name}_{error_type}"] += 1
        
        if PROMETHEUS_AVAILABLE and "agent_errors" in self._metrics:
            self._metrics["agent_errors"].labels(
                agent_name=agent_name,
                error_type=error_type,
            ).inc()
    
    def record_agent_latency(
        self,
        agent_name: str,
        latency: float,
    ) -> None:
        """Record agent latency."""
        self._histograms[f"latency_{agent_name}"].append(latency)
        
        if PROMETHEUS_AVAILABLE and "agent_latency" in self._metrics:
            self._metrics["agent_latency"].labels(
                agent_name=agent_name,
            ).observe(latency)
    
    def record_tool_execution(
        self,
        tool_name: str,
        status: str = "success",
    ) -> None:
        """Record a tool execution."""
        self._counters[f"tool_{tool_name}_{status}"] += 1
        
        if PROMETHEUS_AVAILABLE and "tool_executions" in self._metrics:
            self._metrics["tool_executions"].labels(
                tool_name=tool_name,
                status=status,
            ).inc()
    
    def record_tool_duration(
        self,
        tool_name: str,
        duration: float,
    ) -> None:
        """Record tool execution duration."""
        self._histograms[f"tool_duration_{tool_name}"].append(duration)
        
        if PROMETHEUS_AVAILABLE and "tool_duration" in self._metrics:
            self._metrics["tool_duration"].labels(
                tool_name=tool_name,
            ).observe(duration)
    
    def record_llm_request(
        self,
        provider: str,
        model: str,
        status: str = "success",
    ) -> None:
        """Record an LLM request."""
        self._counters[f"llm_{provider}_{model}_{status}"] += 1
        
        if PROMETHEUS_AVAILABLE and "llm_requests" in self._metrics:
            self._metrics["llm_requests"].labels(
                provider=provider,
                model=model,
                status=status,
            ).inc()
    
    def record_llm_tokens(
        self,
        provider: str,
        model: str,
        token_type: str,
        tokens: int,
    ) -> None:
        """Record LLM token usage."""
        self._counters[f"llm_tokens_{token_type}"] += tokens
        
        if PROMETHEUS_AVAILABLE and "llm_tokens" in self._metrics:
            self._metrics["llm_tokens"].labels(
                provider=provider,
                model=model,
                token_type=token_type,
            ).inc(tokens)
    
    def record_llm_latency(
        self,
        provider: str,
        model: str,
        latency: float,
    ) -> None:
        """Record LLM request latency."""
        if PROMETHEUS_AVAILABLE and "llm_latency" in self._metrics:
            self._metrics["llm_latency"].labels(
                provider=provider,
                model=model,
            ).observe(latency)
    
    def set_active_agents(self, count: int) -> None:
        """Set the number of active agents."""
        self._gauges["active_agents"] = count
        
        if PROMETHEUS_AVAILABLE and "active_agents" in self._metrics:
            self._metrics["active_agents"].set(count)
    
    def set_queued_tasks(self, count: int) -> None:
        """Set the number of queued tasks."""
        self._gauges["queued_tasks"] = count
        
        if PROMETHEUS_AVAILABLE and "queued_tasks" in self._metrics:
            self._metrics["queued_tasks"].set(count)
    
    def get_metrics_summary(self) -> Dict[str, Any]:
        """Get a summary of all metrics."""
        return {
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
            "histograms": {
                k: {
                    "count": len(v),
                    "min": min(v) if v else 0,
                    "max": max(v) if v else 0,
                    "avg": sum(v) / len(v) if v else 0,
                }
                for k, v in self._histograms.items()
            },
            "timestamp": datetime.now().isoformat(),
        }
    
    def export_prometheus(self) -> str:
        """Export metrics in Prometheus format."""
        if not PROMETHEUS_AVAILABLE or not self._registry:
            return "# Prometheus not available"
        
        from io import StringIO
        output = StringIO()
        for metric in self._registry.collect():
            output.write(f"# HELP {metric.name} {metric.documentation}\n")
            output.write(f"# TYPE {metric.name} {metric.type}\n")
            for sample in metric.samples:
                labels = ",".join(f'{k}="{v}"' for k, v in sample.labels.items())
                output.write(f"{sample.name}{{{labels}}} {sample.value}\n")
        return output.getvalue()


_metrics_collector: Optional[MetricsCollector] = None


def get_metrics_collector(config: Optional[MetricsConfig] = None) -> MetricsCollector:
    """Get or create the global metrics collector.
    
    Args:
        config: Optional metrics configuration
        
    Returns:
        MetricsCollector instance
    """
    global _metrics_collector
    if _metrics_collector is None:
        _metrics_collector = MetricsCollector(config)
    return _metrics_collector


def record_agent_metric(
    agent_name: str,
    metric_type: str,
    value: float,
) -> None:
    """Record an agent metric.
    
    Args:
        agent_name: Agent name
        metric_type: Type of metric (request, error, latency)
        value: Metric value
    """
    collector = get_metrics_collector()
    
    if metric_type == "request":
        collector.record_agent_request(agent_name)
    elif metric_type == "error":
        collector.record_agent_error(agent_name)
    elif metric_type == "latency":
        collector.record_agent_latency(agent_name, value)


def record_tool_metric(
    tool_name: str,
    metric_type: str,
    value: float = 0,
) -> None:
    """Record a tool metric.
    
    Args:
        tool_name: Tool name
        metric_type: Type of metric (execution, duration)
        value: Metric value
    """
    collector = get_metrics_collector()
    
    if metric_type == "execution":
        collector.record_tool_execution(tool_name)
    elif metric_type == "duration":
        collector.record_tool_duration(tool_name, value)
