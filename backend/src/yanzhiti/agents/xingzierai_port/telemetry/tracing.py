# -*- coding: utf-8 -*-
"""src.yanzhiti.agents.xingzierai_port Tracing - OpenTelemetry Integration."""

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from functools import wraps
from typing import Any, AsyncGenerator, Callable, Dict, List, Optional

try:
    from opentelemetry import trace
    from opentelemetry.trace import Span, SpanKind, Status, StatusCode
    from opentelemetry.trace.propagation import set_span_in_context
    from opentelemetry.sdk.trace import TracerProvider, SpanProcessor
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
    from opentelemetry.sdk.resources import Resource, SERVICE_NAME
    from opentelemetry.semconv.resource import ResourceAttributes
    OTEL_AVAILABLE = True
except ImportError:
    OTEL_AVAILABLE = False
    trace = None

logger = logging.getLogger(__name__)


@dataclass
class TracingConfig:
    """Configuration for OpenTelemetry tracing."""
    service_name: str = "xingzierai"
    service_version: str = "1.0.0"
    environment: str = os.getenv("ENVIRONMENT", "development")
    enable_console_export: bool = True
    enable_otlp_export: bool = False
    otlp_endpoint: str = os.getenv("OTLP_ENDPOINT", "http://localhost:4317")
    sample_rate: float = 1.0
    max_attributes: int = 100
    max_events: int = 100
    max_links: int = 100


class TracingContext:
    """Global tracing context."""
    
    _instance: Optional["TracingContext"] = None
    _initialized: bool = False
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        if TracingContext._initialized:
            return
        self.config = TracingConfig()
        self._tracer: Optional[Any] = None
        self._provider: Optional[Any] = None
        TracingContext._initialized = True
    
    def initialize(self, config: Optional[TracingConfig] = None) -> None:
        """Initialize OpenTelemetry tracing."""
        if not OTEL_AVAILABLE:
            logger.warning("OpenTelemetry not available, tracing disabled")
            return
        
        if config:
            self.config = config
        
        try:
            resource = Resource.create({
                ResourceAttributes.SERVICE_NAME: self.config.service_name,
                ResourceAttributes.SERVICE_VERSION: self.config.service_version,
                ResourceAttributes.DEPLOYMENT_ENVIRONMENT: self.config.environment,
            })
            
            self._provider = TracerProvider(resource=resource)
            
            if self.config.enable_console_export:
                self._provider.add_span_processor(
                    BatchSpanProcessor(ConsoleSpanExporter())
                )
            
            if self.config.enable_otlp_export:
                try:
                    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
                    self._provider.add_span_processor(
                        BatchSpanProcessor(OTLPSpanExporter(endpoint=self.config.otlp_endpoint))
                    )
                except Exception as e:
                    logger.warning(f"Failed to add OTLP exporter: {e}")
            
            trace.set_tracer_provider(self._provider)
            self._tracer = trace.get_tracer(__name__)
            
            logger.info(f"Tracing initialized: {self.config.service_name}")
        except Exception as e:
            logger.error(f"Failed to initialize tracing: {e}")
    
    @property
    def tracer(self):
        """Get the tracer instance."""
        if self._tracer is None:
            self.initialize()
        return self._tracer


_tracing_context = TracingContext()


def get_tracer(name: str = "xingzierai") -> Any:
    """Get a tracer instance.
    
    Args:
        name: Tracer name
        
    Returns:
        Tracer instance
    """
    return _tracing_context.tracer


def trace_agent_execution(
    agent_name: str,
    agent_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Callable:
    """Decorator to trace agent execution.
    
    Args:
        agent_name: Name of the agent
        agent_id: Optional agent ID
        metadata: Optional metadata
        
    Returns:
        Decorator function
    """
    def decorator(func: Callable) -> Callable:
        if not OTEL_AVAILABLE:
            return func
        
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            tracer = get_tracer()
            with tracer.start_as_current_span(
                f"agent.{agent_name}",
                kind=SpanKind.INTERNAL,
                attributes={
                    "agent.name": agent_name,
                    "agent.id": agent_id or "unknown",
                    "agent.type": "react",
                    **(metadata or {}),
                }
            ) as span:
                try:
                    result = await func(*args, **kwargs)
                    span.set_status(Status(StatusCode.OK))
                    return result
                except Exception as e:
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    span.record_exception(e)
                    raise
        
        @wraps(func)
        def sync_wrapper(*args, **kwargs):
            tracer = get_tracer()
            with tracer.start_as_current_span(
                f"agent.{agent_name}",
                kind=SpanKind.INTERNAL,
                attributes={
                    "agent.name": agent_name,
                    "agent.id": agent_id or "unknown",
                    "agent.type": "react",
                    **(metadata or {}),
                }
            ) as span:
                try:
                    result = func(*args, **kwargs)
                    span.set_status(Status(StatusCode.OK))
                    return result
                except Exception as e:
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    span.record_exception(e)
                    raise
        
        import asyncio
        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return sync_wrapper
    
    return decorator


def trace_tool_execution(
    tool_name: str,
    category: str = "tool",
) -> Callable:
    """Decorator to trace tool execution.
    
    Args:
        tool_name: Name of the tool
        category: Tool category
        
    Returns:
        Decorator function
    """
    def decorator(func: Callable) -> Callable:
        if not OTEL_AVAILABLE:
            return func
        
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            tracer = get_tracer()
            with tracer.start_as_current_span(
                f"tool.{tool_name}",
                kind=SpanKind.CLIENT,
                attributes={
                    "tool.name": tool_name,
                    "tool.category": category,
                }
            ) as span:
                start_time = datetime.now()
                try:
                    result = await func(*args, **kwargs)
                    span.set_status(Status(StatusCode.OK))
                    return result
                except Exception as e:
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    span.record_exception(e)
                    raise
                finally:
                    duration = (datetime.now() - start_time).total_seconds()
                    span.set_attribute("tool.execution_time", duration)
        
        @wraps(func)
        def sync_wrapper(*args, **kwargs):
            tracer = get_tracer()
            with tracer.start_as_current_span(
                f"tool.{tool_name}",
                kind=SpanKind.CLIENT,
                attributes={
                    "tool.name": tool_name,
                    "tool.category": category,
                }
            ) as span:
                start_time = datetime.now()
                try:
                    result = func(*args, **kwargs)
                    span.set_status(Status(StatusCode.OK))
                    return result
                except Exception as e:
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    span.record_exception(e)
                    raise
                finally:
                    duration = (datetime.now() - start_time).total_seconds()
                    span.set_attribute("tool.execution_time", duration)
        
        import asyncio
        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return sync_wrapper
    
    return decorator


def trace_llm_call(
    model_name: str,
    provider: str = "openai",
) -> Callable:
    """Decorator to trace LLM API calls.
    
    Args:
        model_name: Name of the model
        provider: LLM provider
        
    Returns:
        Decorator function
    """
    def decorator(func: Callable) -> Callable:
        if not OTEL_AVAILABLE:
            return func
        
        @wraps(func)
        async def async_wrapper(*args, **kwargs):
            tracer = get_tracer()
            with tracer.start_as_current_span(
                f"llm.{provider}.{model_name}",
                kind=SpanKind.CLIENT,
                attributes={
                    "llm.model": model_name,
                    "llm.provider": provider,
                }
            ) as span:
                try:
                    result = await func(*args, **kwargs)
                    span.set_status(Status(StatusCode.OK))
                    
                    if hasattr(result, 'usage'):
                        span.set_attribute("llm.usage.prompt_tokens", result.usage.prompt_tokens)
                        span.set_attribute("llm.usage.completion_tokens", result.usage.completion_tokens)
                        span.set_attribute("llm.usage.total_tokens", result.usage.total_tokens)
                    
                    return result
                except Exception as e:
                    span.set_status(Status(StatusCode.ERROR, str(e)))
                    span.record_exception(e)
                    raise
        
        import asyncio
        if asyncio.iscoroutinefunction(func):
            return async_wrapper
        return func
    
    return decorator


def setup_tracing(config: Optional[TracingConfig] = None) -> None:
    """Setup tracing with configuration.
    
    Args:
        config: Tracing configuration
    """
    _tracing_context.initialize(config)
