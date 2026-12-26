# -*- coding: utf-8 -*-
"""Resilient Executor - Exception Handling and Recovery

Based on Agentic Design Patterns Chapter 17:
- Exception handling and recovery
- Retry mechanisms with exponential backoff
- Circuit breaker pattern
- Graceful degradation
- State persistence and checkpointing
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional, TypeVar
from functools import wraps

logger = logging.getLogger(__name__)

T = TypeVar('T')


class RetryStrategy(Enum):
    """Retry strategies."""
    FIXED = "fixed"
    EXPONENTIAL = "exponential"
    LINEAR = "linear"


class CircuitState(Enum):
    """Circuit breaker states."""
    CLOSED = "closed"      # Normal operation
    OPEN = "open"          # Failing, reject requests
    HALF_OPEN = "half_open"  # Testing if service recovered


@dataclass
class RetryConfig:
    """Retry configuration."""
    max_retries: int = 3
    base_delay: float = 1.0
    max_delay: float = 60.0
    strategy: RetryStrategy = RetryStrategy.EXPONENTIAL
    retryable_exceptions: tuple = (Exception,)


@dataclass
class CircuitBreakerConfig:
    """Circuit breaker configuration."""
    failure_threshold: int = 5
    recovery_timeout: float = 60.0
    half_open_max_calls: int = 3


@dataclass
class ExecutionResult:
    """Execution result with metadata."""
    success: bool
    result: Any = None
    error: Optional[str] = None
    attempts: int = 1
    duration_ms: float = 0.0
    fallback_used: bool = False


class RetryExecutor:
    """Executor with retry capabilities."""
    
    def __init__(self, config: Optional[RetryConfig] = None):
        self.config = config or RetryConfig()
    
    def execute(
        self,
        func: Callable[..., T],
        *args,
        **kwargs
    ) -> ExecutionResult:
        """Execute function with retry logic.
        
        Args:
            func: Function to execute
            *args: Function arguments
            **kwargs: Function keyword arguments
            
        Returns:
            Execution result
        """
        start_time = time.time()
        last_error = None
        
        for attempt in range(1, self.config.max_retries + 1):
            try:
                result = func(*args, **kwargs)
                duration = (time.time() - start_time) * 1000
                
                return ExecutionResult(
                    success=True,
                    result=result,
                    attempts=attempt,
                    duration_ms=duration,
                )
                
            except self.config.retryable_exceptions as e:
                last_error = e
                logger.warning(f"Attempt {attempt} failed: {e}")
                
                if attempt < self.config.max_retries:
                    delay = self._calculate_delay(attempt)
                    logger.info(f"Retrying in {delay:.2f}s...")
                    time.sleep(delay)
        
        # All retries exhausted
        duration = (time.time() - start_time) * 1000
        return ExecutionResult(
            success=False,
            error=str(last_error),
            attempts=self.config.max_retries,
            duration_ms=duration,
        )
    
    def _calculate_delay(self, attempt: int) -> float:
        """Calculate delay before next retry.
        
        Args:
            attempt: Current attempt number
            
        Returns:
            Delay in seconds
        """
        if self.config.strategy == RetryStrategy.FIXED:
            return self.config.base_delay
        
        elif self.config.strategy == RetryStrategy.LINEAR:
            return self.config.base_delay * attempt
        
        else:  # EXPONENTIAL
            delay = self.config.base_delay * (2 ** (attempt - 1))
            return min(delay, self.config.max_delay)


class CircuitBreaker:
    """Circuit breaker for fault tolerance."""
    
    def __init__(self, config: Optional[CircuitBreakerConfig] = None):
        self.config = config or CircuitBreakerConfig()
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self.success_count = 0
        self.last_failure_time: Optional[float] = None
        self.half_open_calls = 0
    
    def call(self, func: Callable[..., T], *args, **kwargs) -> ExecutionResult:
        """Call function with circuit breaker protection.
        
        Args:
            func: Function to call
            *args: Function arguments
            **kwargs: Function keyword arguments
            
        Returns:
            Execution result
        """
        if self.state == CircuitState.OPEN:
            if self._should_attempt_reset():
                self.state = CircuitState.HALF_OPEN
                self.half_open_calls = 0
                logger.info("Circuit breaker entering half-open state")
            else:
                return ExecutionResult(
                    success=False,
                    error="Circuit breaker is OPEN",
                    fallback_used=True,
                )
        
        try:
            result = func(*args, **kwargs)
            self._on_success()
            return ExecutionResult(success=True, result=result)
            
        except Exception as e:
            self._on_failure()
            return ExecutionResult(success=False, error=str(e))
    
    def _should_attempt_reset(self) -> bool:
        """Check if circuit should attempt reset."""
        if self.last_failure_time is None:
            return True
        return time.time() - self.last_failure_time >= self.config.recovery_timeout
    
    def _on_success(self):
        """Handle successful call."""
        if self.state == CircuitState.HALF_OPEN:
            self.half_open_calls += 1
            if self.half_open_calls >= self.config.half_open_max_calls:
                self.state = CircuitState.CLOSED
                self.failure_count = 0
                logger.info("Circuit breaker closed")
        else:
            self.failure_count = 0
    
    def _on_failure(self):
        """Handle failed call."""
        self.failure_count += 1
        self.last_failure_time = time.time()
        
        if self.state == CircuitState.HALF_OPEN:
            self.state = CircuitState.OPEN
            logger.warning("Circuit breaker opened due to failure in half-open state")
        elif self.failure_count >= self.config.failure_threshold:
            self.state = CircuitState.OPEN
            logger.warning(f"Circuit breaker opened after {self.failure_count} failures")


class ResilientExecutor:
    """Resilient executor combining retry and circuit breaker."""
    
    def __init__(
        self,
        retry_config: Optional[RetryConfig] = None,
        circuit_config: Optional[CircuitBreakerConfig] = None,
    ):
        self.retry_executor = RetryExecutor(retry_config)
        self.circuit_breaker = CircuitBreaker(circuit_config)
        self.fallback_functions: dict[str, Callable] = {}
    
    def register_fallback(self, name: str, func: Callable):
        """Register a fallback function.
        
        Args:
            name: Function name
            func: Fallback function
        """
        self.fallback_functions[name] = func
    
    def execute(
        self,
        func: Callable[..., T],
        *args,
        fallback: Optional[Callable] = None,
        **kwargs
    ) -> ExecutionResult:
        """Execute function with full resilience.
        
        Args:
            func: Primary function
            *args: Function arguments
            fallback: Optional fallback function
            **kwargs: Function keyword arguments
            
        Returns:
            Execution result
        """
        # Try with circuit breaker and retry
        result = self.circuit_breaker.call(
            self.retry_executor.execute,
            func,
            *args,
            **kwargs
        )
        
        if result.success:
            return result
        
        # Try fallback if available
        if fallback:
            logger.info("Using fallback function")
            try:
                fallback_result = fallback(*args, **kwargs)
                return ExecutionResult(
                    success=True,
                    result=fallback_result,
                    fallback_used=True,
                )
            except Exception as e:
                logger.error(f"Fallback also failed: {e}")
        
        return result


def resilient(
    max_retries: int = 3,
    base_delay: float = 1.0,
    retryable_exceptions: tuple = (Exception,),
):
    """Decorator for resilient function execution.
    
    Args:
        max_retries: Maximum retry attempts
        base_delay: Base delay between retries
        retryable_exceptions: Exceptions to retry on
        
    Returns:
        Decorator function
    """
    config = RetryConfig(
        max_retries=max_retries,
        base_delay=base_delay,
        retryable_exceptions=retryable_exceptions,
    )
    executor = RetryExecutor(config)
    
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            result = executor.execute(func, *args, **kwargs)
            if result.success:
                return result.result
            else:
                raise Exception(result.error)
        return wrapper
    return decorator


# Global resilient executor
_resilient_executor: Optional[ResilientExecutor] = None


def get_resilient_executor() -> ResilientExecutor:
    """Get global resilient executor."""
    global _resilient_executor
    if _resilient_executor is None:
        _resilient_executor = ResilientExecutor()
    return _resilient_executor
