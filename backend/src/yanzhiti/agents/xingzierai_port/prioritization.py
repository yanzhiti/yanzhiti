# -*- coding: utf-8 -*-
"""Prioritization - Task Priority Management System

Based on Agentic Design Patterns Chapter 20:
- Task evaluation and scoring
- Priority queues
- Dynamic priority adjustment
- Resource-aware scheduling
"""

from __future__ import annotations

import heapq
import logging
from dataclasses import dataclass, field
from typing import Any, Optional, List, Dict, Callable
from datetime import datetime, timedelta
from enum import Enum
from collections import defaultdict

logger = logging.getLogger(__name__)


class PriorityLevel(Enum):
    """Priority levels."""
    CRITICAL = 1
    HIGH = 2
    MEDIUM = 3
    LOW = 4
    BACKGROUND = 5


class TaskStatus(Enum):
    """Task statuses."""
    PENDING = "pending"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class Task:
    """Task with priority information."""
    task_id: str
    description: str
    priority: PriorityLevel = PriorityLevel.MEDIUM
    status: TaskStatus = TaskStatus.PENDING
    created_at: datetime = field(default_factory=datetime.now)
    deadline: Optional[datetime] = None
    dependencies: List[str] = field(default_factory=list)
    estimated_duration: float = 0.0  # in minutes
    resource_requirements: Dict[str, float] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    score: float = 0.0
    
    def __lt__(self, other: Task) -> bool:
        """Compare tasks for priority queue."""
        return self.score < other.score


class PrioritizationEngine:
    """Engine for task prioritization.
    
    Implements multiple prioritization strategies:
    - Deadline-based
    - Resource-aware
    - Dependency-aware
    - Dynamic priority adjustment
    """
    
    def __init__(self):
        self.tasks: Dict[str, Task] = {}
        self.priority_queue: List[tuple] = []  # (score, task_id)
        self.completed_tasks: List[Task] = []
        self.scheduling_policies: List[Callable] = []
        self.resource_pool: Dict[str, float] = {}  # resource_name -> available_amount
        
        # Register default policies
        self._register_default_policies()
    
    def _register_default_policies(self):
        """Register default scheduling policies."""
        self.scheduling_policies.extend([
            self._deadline_policy,
            self._resource_policy,
            self._dependency_policy,
        ])
    
    def add_task(self, task: Task) -> bool:
        """Add a task to the system.
        
        Args:
            task: Task to add
            
        Returns:
            True if successful
        """
        if task.task_id in self.tasks:
            logger.warning(f"Task {task.task_id} already exists")
            return False
        
        # Calculate initial priority score
        task.score = self._calculate_priority_score(task)
        
        self.tasks[task.task_id] = task
        heapq.heappush(self.priority_queue, (task.score, task.task_id))
        
        logger.info(f"Added task: {task.task_id} (priority: {task.priority.name})")
        return True
    
    def _calculate_priority_score(self, task: Task) -> float:
        """Calculate priority score for a task.
        
        Lower score = higher priority
        """
        score = 0.0
        
        # Base priority
        score += task.priority.value * 10
        
        # Apply all policies
        for policy in self.scheduling_policies:
            score += policy(task)
        
        return score
    
    def _deadline_policy(self, task: Task) -> float:
        """Deadline-based prioritization."""
        if task.deadline is None:
            return 50  # No deadline = lower priority
        
        now = datetime.now()
        time_to_deadline = (task.deadline - now).total_seconds() / 3600  # hours
        
        if time_to_deadline < 0:
            return -100  # Overdue = highest priority
        elif time_to_deadline < 1:
            return -50  # Due within 1 hour
        elif time_to_deadline < 24:
            return -20  # Due within 24 hours
        else:
            return max(0, 50 - time_to_deadline / 24)  # Gradual increase
    
    def _resource_policy(self, task: Task) -> float:
        """Resource-aware prioritization."""
        penalty = 0.0
        
        for resource, amount in task.resource_requirements.items():
            available = self.resource_pool.get(resource, 0)
            if available < amount:
                # Resource not available, add penalty
                penalty += (amount - available) * 10
        
        return penalty
    
    def _dependency_policy(self, task: Task) -> float:
        """Dependency-aware prioritization."""
        if not task.dependencies:
            return 0
        
        # Check if dependencies are completed
        incomplete_deps = 0
        for dep_id in task.dependencies:
            dep_task = self.tasks.get(dep_id)
            if dep_task and dep_task.status != TaskStatus.COMPLETED:
                incomplete_deps += 1
        
        # Add penalty for incomplete dependencies
        return incomplete_deps * 20
    
    def get_next_task(self) -> Optional[Task]:
        """Get the next task to execute.
        
        Returns:
            Next task or None if queue is empty
        """
        while self.priority_queue:
            score, task_id = heapq.heappop(self.priority_queue)
            task = self.tasks.get(task_id)
            
            if task and task.status == TaskStatus.PENDING:
                # Check if dependencies are satisfied
                deps_satisfied = all(
                    self.tasks.get(dep_id) and 
                    self.tasks[dep_id].status == TaskStatus.COMPLETED
                    for dep_id in task.dependencies
                )
                
                if deps_satisfied:
                    task.status = TaskStatus.SCHEDULED
                    return task
                else:
                    # Re-queue with updated score
                    task.score = self._calculate_priority_score(task)
                    heapq.heappush(self.priority_queue, (task.score, task_id))
        
        return None
    
    def complete_task(self, task_id: str, success: bool = True) -> bool:
        """Mark a task as completed.
        
        Args:
            task_id: Task ID
            success: Whether task succeeded
            
        Returns:
            True if successful
        """
        if task_id not in self.tasks:
            return False
        
        task = self.tasks[task_id]
        task.status = TaskStatus.COMPLETED if success else TaskStatus.FAILED
        
        self.completed_tasks.append(task)
        
        # Release resources
        for resource, amount in task.resource_requirements.items():
            self.resource_pool[resource] = self.resource_pool.get(resource, 0) + amount
        
        logger.info(f"Completed task: {task_id} (success: {success})")
        return True
    
    def update_task_priority(self, task_id: str, new_priority: PriorityLevel) -> bool:
        """Update task priority.
        
        Args:
            task_id: Task ID
            new_priority: New priority level
            
        Returns:
            True if successful
        """
        if task_id not in self.tasks:
            return False
        
        task = self.tasks[task_id]
        task.priority = new_priority
        task.score = self._calculate_priority_score(task)
        
        # Re-add to queue with new score
        heapq.heappush(self.priority_queue, (task.score, task_id))
        
        logger.info(f"Updated priority for task {task_id}: {new_priority.name}")
        return True
    
    def allocate_resources(self, task_id: str) -> bool:
        """Allocate resources for a task.
        
        Args:
            task_id: Task ID
            
        Returns:
            True if resources allocated successfully
        """
        if task_id not in self.tasks:
            return False
        
        task = self.tasks[task_id]
        
        # Check resource availability
        for resource, amount in task.resource_requirements.items():
            available = self.resource_pool.get(resource, 0)
            if available < amount:
                logger.warning(f"Insufficient {resource} for task {task_id}")
                return False
        
        # Allocate resources
        for resource, amount in task.resource_requirements.items():
            self.resource_pool[resource] -= amount
        
        task.status = TaskStatus.IN_PROGRESS
        logger.info(f"Allocated resources for task: {task_id}")
        return True
    
    def add_resource(self, resource_name: str, amount: float):
        """Add resource to pool.
        
        Args:
            resource_name: Resource name
            amount: Amount to add
        """
        self.resource_pool[resource_name] = self.resource_pool.get(resource_name, 0) + amount
        logger.info(f"Added {amount} {resource_name} to resource pool")
    
    def get_task_stats(self) -> Dict[str, Any]:
        """Get task statistics."""
        status_counts = defaultdict(int)
        priority_counts = defaultdict(int)
        
        for task in self.tasks.values():
            status_counts[task.status.value] += 1
            priority_counts[task.priority.name] += 1
        
        return {
            "total_tasks": len(self.tasks),
            "completed_tasks": len(self.completed_tasks),
            "pending_tasks": status_counts[TaskStatus.PENDING.value],
            "in_progress_tasks": status_counts[TaskStatus.IN_PROGRESS.value],
            "by_priority": dict(priority_counts),
            "by_status": dict(status_counts),
            "resource_pool": self.resource_pool.copy()
        }
    
    def get_queue_snapshot(self) -> List[Dict[str, Any]]:
        """Get current queue snapshot."""
        snapshot = []
        
        for score, task_id in sorted(self.priority_queue):
            task = self.tasks.get(task_id)
            if task and task.status == TaskStatus.PENDING:
                snapshot.append({
                    "task_id": task_id,
                    "description": task.description,
                    "priority": task.priority.name,
                    "score": score,
                    "deadline": task.deadline.isoformat() if task.deadline else None
                })
        
        return snapshot[:20]  # Return top 20


class AdaptivePrioritizer:
    """Adaptive prioritization based on system load and performance."""
    
    def __init__(self, engine: PrioritizationEngine):
        self.engine = engine
        self.performance_history: List[Dict[str, Any]] = []
        self.adaptation_enabled = True
    
    def adapt_priorities(self):
        """Dynamically adjust priorities based on system performance."""
        if not self.adaptation_enabled:
            return
        
        stats = self.engine.get_task_stats()
        
        # If too many high priority tasks, boost medium tasks
        high_count = stats["by_priority"].get("HIGH", 0)
        medium_count = stats["by_priority"].get("MEDIUM", 0)
        
        if high_count > 10 and medium_count > 0:
            # Boost some medium tasks to prevent starvation
            for task in self.engine.tasks.values():
                if task.priority == PriorityLevel.MEDIUM:
                    if task.task_id.endswith("0"):  # Boost every 10th task
                        self.engine.update_task_priority(task.task_id, PriorityLevel.HIGH)
                        logger.info(f"Boosted task {task.task_id} to HIGH priority")
    
    def record_performance(self, task_id: str, execution_time: float, success: bool):
        """Record task performance for future adaptation."""
        self.performance_history.append({
            "task_id": task_id,
            "execution_time": execution_time,
            "success": success,
            "timestamp": datetime.now().isoformat()
        })
        
        # Keep history manageable
        if len(self.performance_history) > 1000:
            self.performance_history = self.performance_history[-500:]


# Global instance
_prioritization_engine: Optional[PrioritizationEngine] = None


def get_prioritization_engine() -> PrioritizationEngine:
    """Get global prioritization engine instance.
    
    Returns:
        PrioritizationEngine instance
    """
    global _prioritization_engine
    if _prioritization_engine is None:
        _prioritization_engine = PrioritizationEngine()
    return _prioritization_engine
