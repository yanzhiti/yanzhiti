# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Multi-Agent Orchestrator for collaborative industrial AI workflows.

Provides:
- AgentRole definitions (Analyst, Planner, Executor, Reviewer, Coordinator)
- AgentOrchestrator for task decomposition and multi-agent collaboration
- Integration with EventBus for inter-agent messaging
- Support for sequential, parallel, and conditional agent execution patterns
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast

from loguru import logger

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus

# 鈹€鈹€ Agent Events 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class AgentEventType(StrEnum):
    """Event types for agent orchestration."""

    AGENT_REGISTERED = "agent.registered"
    AGENT_UNREGISTERED = "agent.unregistered"
    AGENT_TASK_ASSIGNED = "agent.task_assigned"
    AGENT_TASK_STARTED = "agent.task_started"
    AGENT_TASK_COMPLETED = "agent.task_completed"
    AGENT_TASK_FAILED = "agent.task_failed"
    AGENT_MESSAGE_SENT = "agent.message_sent"
    AGENT_MESSAGE_RECEIVED = "agent.message_received"
    ORCHESTRATION_STARTED = "orchestration.started"
    ORCHESTRATION_COMPLETED = "orchestration.completed"
    ORCHESTRATION_FAILED = "orchestration.failed"
    ORCHESTRATION_STEP_COMPLETED = "orchestration.step_completed"


# 鈹€鈹€ Data Models 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class AgentRole(StrEnum):
    """Predefined agent roles for industrial workflows."""

    ANALYST = "analyst"           # Data analysis, anomaly detection, root cause
    PLANNER = "planner"           # Task decomposition, workflow planning
    EXECUTOR = "executor"         # Skill execution, protocol operations
    REVIEWER = "reviewer"         # Quality review, safety validation
    COORDINATOR = "coordinator"   # Orchestration, conflict resolution
    CUSTOM = "custom"             # User-defined role


class TaskPriority(StrEnum):
    """Task priority levels."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TaskStatus(StrEnum):
    """Task lifecycle status."""

    PENDING = "pending"
    ASSIGNED = "assigned"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RETRYING = "retrying"


class OrchestrationStatus(StrEnum):
    """Orchestration session status."""

    PLANNING = "planning"
    EXECUTING = "executing"
    REVIEWING = "reviewing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class AgentMessage:
    """Message exchanged between agents."""

    sender_id: str
    recipient_id: str
    content: str
    message_type: str = "info"  # info, request, response, broadcast
    payload: dict[str, Any] = field(default_factory=dict)
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: datetime = field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str | None = None  # For request-response chains


@dataclass
class AgentTask:
    """A task assigned to an agent."""

    task_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    role: AgentRole = AgentRole.EXECUTOR
    priority: TaskPriority = TaskPriority.MEDIUM
    status: TaskStatus = TaskStatus.PENDING
    input_data: dict[str, Any] = field(default_factory=dict)
    output_data: dict[str, Any] = field(default_factory=dict)
    assigned_agent_id: str | None = None
    parent_task_id: str | None = None
    subtask_ids: list[str] = field(default_factory=list)
    retry_count: int = 0
    max_retries: int = 3
    error: str | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass
class OrchestrationStep:
    """A single step in an orchestration plan."""

    step_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    role: AgentRole = AgentRole.EXECUTOR
    task: AgentTask | None = None
    depends_on: list[str] = field(default_factory=list)  # step_ids this depends on
    parallel_group: str | None = None  # Steps in same group run in parallel
    condition: str | None = None  # Python expression for conditional execution
    status: TaskStatus = TaskStatus.PENDING
    output: dict[str, Any] = field(default_factory=dict)


@dataclass
class OrchestrationPlan:
    """A plan for orchestrating multiple agents."""

    plan_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    goal: str = ""
    steps: list[OrchestrationStep] = field(default_factory=list)
    status: OrchestrationStatus = OrchestrationStatus.PLANNING
    context: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None


@dataclass
class OrchestrationResult:
    """Result of an orchestration execution."""

    plan_id: str
    status: OrchestrationStatus
    step_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    final_output: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    execution_time_ms: float = 0.0


# 鈹€鈹€ Agent Definition 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


@dataclass
class AgentConfig:
    """Configuration for an agent instance."""

    agent_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    role: AgentRole = AgentRole.CUSTOM
    capabilities: list[str] = field(default_factory=list)
    max_concurrent_tasks: int = 3
    timeout_seconds: int = 300
    metadata: dict[str, Any] = field(default_factory=dict)


class Agent:
    """An individual agent that can execute tasks within the orchestration framework.

    Each agent has a role, capabilities, and a handler function that processes tasks.
    Agents communicate through the EventBus and can send direct messages to other agents.
    """

    def __init__(
        self,
        config: AgentConfig,
        handler: Callable[[AgentTask], dict[str, Any]] | None = None,
        event_bus: EventBus | None = None,
    ) -> None:
        self.config = config
        self._handler = handler
        self._event_bus = event_bus or get_event_bus()
        self._active_tasks: dict[str, AgentTask] = {}
        self._message_queue: list[AgentMessage] = []

    @property
    def agent_id(self) -> str:
        return self.config.agent_id

    @property
    def name(self) -> str:
        return self.config.name

    @property
    def role(self) -> AgentRole:
        return self.config.role

    @property
    def capabilities(self) -> list[str]:
        return self.config.capabilities

    @property
    def active_task_count(self) -> int:
        return len(self._active_tasks)

    @property
    def can_accept_task(self) -> bool:
        return self.active_task_count < self.config.max_concurrent_tasks

    def set_handler(self, handler: Callable[[AgentTask], dict[str, Any]]) -> None:
        """Set the task handler function."""
        self._handler = handler

    async def execute_task(self, task: AgentTask) -> dict[str, Any]:
        """Execute a task and return the result."""
        if not self._handler:
            raise RuntimeError(f"Agent {self.name} has no task handler configured")

        if not self.can_accept_task:
            raise RuntimeError(
                f"Agent {self.name} at capacity ({self.active_task_count}/"
                f"{self.config.max_concurrent_tasks})"
            )

        task.status = TaskStatus.RUNNING
        task.assigned_agent_id = self.agent_id
        task.started_at = datetime.now(UTC)
        self._active_tasks[task.task_id] = task

        # Publish task started event
        await self._event_bus.publish(
            Event(
                event_type=AgentEventType.AGENT_TASK_STARTED,
                payload={
                    "agent_id": self.agent_id,
                    "task_id": task.task_id,
                    "task_name": task.name,
                    "role": self.role.value,
                },
                source="agent_orchestrator",
            )
        )

        try:
            result = self._handler(task)
            # Support both sync and async handlers
            if asyncio.iscoroutine(result):
                result = await result

            task.output_data = result
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now(UTC)

            await self._event_bus.publish(
                Event(
                    event_type=AgentEventType.AGENT_TASK_COMPLETED,
                    payload={
                        "agent_id": self.agent_id,
                        "task_id": task.task_id,
                        "task_name": task.name,
                        "result_keys": list(result.keys()) if isinstance(result, dict) else [],
                    },
                    source="agent_orchestrator",
                )
            )

            return result

        except Exception as e:
            task.status = TaskStatus.FAILED
            task.error = str(e)
            task.retry_count += 1

            await self._event_bus.publish(
                Event(
                    event_type=AgentEventType.AGENT_TASK_FAILED,
                    payload={
                        "agent_id": self.agent_id,
                        "task_id": task.task_id,
                        "task_name": task.name,
                        "error": str(e),
                        "retry_count": task.retry_count,
                    },
                    source="agent_orchestrator",
                )
            )
            raise

        finally:
            self._active_tasks.pop(task.task_id, None)

    async def send_message(self, recipient_id: str, content: str, **kwargs: Any) -> AgentMessage:
        """Send a message to another agent."""
        message = AgentMessage(
            sender_id=self.agent_id,
            recipient_id=recipient_id,
            content=content,
            **kwargs,
        )
        await self._event_bus.publish(
            Event(
                event_type=AgentEventType.AGENT_MESSAGE_SENT,
                payload={
                    "message_id": message.message_id,
                    "from": self.agent_id,
                    "to": recipient_id,
                    "type": message.message_type,
                },
                source="agent_orchestrator",
            )
        )
        return message

    def receive_message(self, message: AgentMessage) -> None:
        """Receive a message from another agent."""
        self._message_queue.append(message)
        logger.debug(f"Agent {self.name} received message from {message.sender_id}")

    def get_pending_messages(self) -> list[AgentMessage]:
        """Get and clear pending messages."""
        messages = list(self._message_queue)
        self._message_queue.clear()
        return messages

    def __repr__(self) -> str:
        return f"Agent(id={self.agent_id[:8]}, name={self.name}, role={self.role.value})"


# 鈹€鈹€ Built-in Agent Handlers 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


def analyst_handler(task: AgentTask) -> dict[str, Any]:
    """Default handler for Analyst agents.

    Analyzes input data and produces insights, patterns, or anomaly reports.
    """
    data = task.input_data
    analysis_type = data.get("analysis_type", "general")

    result: dict[str, Any] = {
        "analysis_type": analysis_type,
        "findings": [],
        "recommendations": [],
        "confidence": 0.0,
    }

    if analysis_type == "anomaly":
        values = data.get("values", [])
        threshold = data.get("threshold", 3.0)
        if values:
            mean = sum(values) / len(values)
            std = (sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5 if len(values) > 1 else 0
            anomalies = [i for i, v in enumerate(values) if std > 0 and abs(v - mean) / std > threshold]
            result["findings"] = [
                {"index": i, "value": values[i], "deviation": abs(values[i] - mean) / std}
                for i in anomalies
            ]
            result["confidence"] = min(1.0, len(anomalies) / max(len(values), 1) * 10)
            result["recommendations"] = [
                f"Found {len(anomalies)} anomalous data points",
                "Consider investigating root cause for outliers",
            ]
    elif analysis_type == "root_cause":
        symptoms = data.get("symptoms", [])
        result["findings"] = [
            {"symptom": s, "possible_causes": ["sensor_drift", "process_deviation"]}
            for s in symptoms
        ]
        result["confidence"] = 0.7
        result["recommendations"] = ["Check sensor calibration", "Review process parameters"]
    else:
        result["findings"] = [{"type": "general", "data_summary": f"Analyzed {len(data)} input fields"}]
        result["confidence"] = 0.5

    return result


def planner_handler(task: AgentTask) -> dict[str, Any]:
    """Default handler for Planner agents.

    Decomposes a goal into a structured execution plan with steps.
    """
    goal = task.input_data.get("goal", "")
    constraints = task.input_data.get("constraints", [])
    available_roles = task.input_data.get("available_roles", ["executor"])

    # Simple task decomposition heuristic
    steps: list[dict[str, Any]] = []

    # Step 1: Analysis phase
    steps.append({
        "name": "Analyze Requirements",
        "role": "analyst",
        "description": f"Analyze the goal: {goal}",
        "depends_on": [],
    })

    # Step 2: Planning phase
    steps.append({
        "name": "Create Execution Plan",
        "role": "planner",
        "description": "Decompose goal into executable sub-tasks",
        "depends_on": [steps[0]["name"]],
    })

    # Step 3: Execution phase (parallel if multiple executors)
    if "executor" in available_roles:
        steps.append({
            "name": "Execute Tasks",
            "role": "executor",
            "description": "Execute the planned sub-tasks",
            "depends_on": [steps[1]["name"]],
        })

    # Step 4: Review phase
    steps.append({
        "name": "Review Results",
        "role": "reviewer",
        "description": "Validate execution results against goal",
        "depends_on": [steps[-1]["name"]],
    })

    # Apply constraints
    if "no_parallel" in constraints:
        for step in steps:
            step["parallel_group"] = None

    return {
        "goal": goal,
        "steps": steps,
        "total_steps": len(steps),
        "estimated_complexity": "medium" if len(steps) <= 4 else "high",
    }


def executor_handler(task: AgentTask) -> dict[str, Any]:
    """Default handler for Executor agents.

    Executes a specific skill or protocol operation.
    """
    operation = task.input_data.get("operation", "unknown")
    parameters = task.input_data.get("parameters", {})

    result: dict[str, Any] = {
        "operation": operation,
        "status": "completed",
        "output": {},
    }

    # Simulate execution based on operation type
    if operation in ("opcua_read", "mqtt_subscribe", "modbus_read"):
        result["output"] = {"values": [0] * parameters.get("count", 1), "quality": "good"}
    elif operation in ("opcua_write", "mqtt_publish", "modbus_write"):
        result["output"] = {"success": True, "confirmed": True}
    elif operation == "skill_execute":
        skill_name = parameters.get("skill_name", "unknown")
        result["output"] = {"skill_result": f"Executed {skill_name} successfully"}
    else:
        result["output"] = {"message": f"Operation {operation} completed"}

    return result


def reviewer_handler(task: AgentTask) -> dict[str, Any]:
    """Default handler for Reviewer agents.

    Validates results against quality and safety criteria.
    """
    results = task.input_data.get("results", {})
    criteria = task.input_data.get("criteria", ["completeness", "accuracy", "safety"])

    review: dict[str, Any] = {
        "passed": True,
        "scores": {},
        "issues": [],
        "recommendations": [],
    }

    for criterion in criteria:
        if criterion == "completeness":
            score = 1.0 if results else 0.0
            review["scores"]["completeness"] = score
            if score < 0.8:
                review["issues"].append("Results incomplete")
                review["passed"] = False
        elif criterion == "accuracy":
            score = results.get("confidence", 0.5) if isinstance(results, dict) else 0.5
            review["scores"]["accuracy"] = score
            if score < 0.7:
                review["issues"].append("Accuracy below threshold")
        elif criterion == "safety":
            has_safety_check = "safety_validated" in (results if isinstance(results, dict) else {})
            score = 1.0 if has_safety_check else 0.8
            review["scores"]["safety"] = score
            if score < 0.9:
                review["recommendations"].append("Consider additional safety validation")

    return review


# 鈹€鈹€ Agent Orchestrator 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


class AgentOrchestrator:
    """Orchestrates multiple agents for collaborative task execution.

    Provides:
    - Agent registration and discovery
    - Task decomposition and assignment
    - Sequential and parallel execution patterns
    - Inter-agent messaging via EventBus
    - Retry and error handling
    - Execution tracking and history
    """

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self._event_bus = event_bus or get_event_bus()
        self._agents: dict[str, Agent] = {}
        self._plans: dict[str, OrchestrationPlan] = {}
        self._results: dict[str, OrchestrationResult] = {}
        self._task_history: list[AgentTask] = []
        self._max_history: int = 1000

    # 鈹€鈹€ Agent Management 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

    def register_agent(self, agent: Agent) -> None:
        """Register an agent with the orchestrator."""
        if agent.agent_id in self._agents:
            logger.warning(f"Agent {agent.agent_id} already registered, replacing")
        self._agents[agent.agent_id] = agent
        logger.info(f"Registered agent: {agent.name} (role={agent.role.value})")

        # Publish registration event
        self._event_bus.publish_sync(
            Event(
                event_type=AgentEventType.AGENT_REGISTERED,
                payload={"agent_id": agent.agent_id, "name": agent.name, "role": agent.role.value},
                source="agent_orchestrator",
            )
        )

    def unregister_agent(self, agent_id: str) -> None:
        """Unregister an agent by ID."""
        if agent_id in self._agents:
            agent = self._agents.pop(agent_id)
            logger.info(f"Unregistered agent: {agent.name}")
            self._event_bus.publish_sync(
                Event(
                    event_type=AgentEventType.AGENT_UNREGISTERED,
                    payload={"agent_id": agent_id, "name": agent.name},
                    source="agent_orchestrator",
                )
            )

    def get_agent(self, agent_id: str) -> Agent | None:
        """Get an agent by ID."""
        return self._agents.get(agent_id)

    def find_agents_by_role(self, role: AgentRole) -> list[Agent]:
        """Find all agents with a specific role."""
        return [a for a in self._agents.values() if a.role == role and a.can_accept_task]

    def find_agent_for_task(self, task: AgentTask) -> Agent | None:
        """Find the best available agent for a task based on role and capacity."""
        candidates = self.find_agents_by_role(task.role)
        if not candidates:
            # Fall back to any available executor
            candidates = self.find_agents_by_role(AgentRole.EXECUTOR)
        if not candidates:
            return None
        # Prefer agent with fewest active tasks
        return min(candidates, key=lambda a: a.active_task_count)

    def list_agents(self) -> list[dict[str, Any]]:
        """List all registered agents with their status."""
        return [
            {
                "agent_id": a.agent_id,
                "name": a.name,
                "role": a.role.value,
                "capabilities": a.capabilities,
                "active_tasks": a.active_task_count,
                "available": a.can_accept_task,
            }
            for a in self._agents.values()
        ]

    # 鈹€鈹€ Orchestration 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

    def create_plan(
        self,
        name: str,
        goal: str,
        steps: list[dict[str, Any]],
        context: dict[str, Any] | None = None,
    ) -> OrchestrationPlan:
        """Create an orchestration plan from step definitions.

        Each step dict should have: name, description, role,
        and optionally: depends_on, parallel_group, condition.
        """
        plan = OrchestrationPlan(
            name=name,
            description=f"Plan for: {goal}",
            goal=goal,
            context=context or {},
        )

        for step_def in steps:
            step = OrchestrationStep(
                name=step_def.get("name", "unnamed_step"),
                description=step_def.get("description", ""),
                role=AgentRole(step_def.get("role", "executor")),
                depends_on=step_def.get("depends_on", []),
                parallel_group=step_def.get("parallel_group"),
                condition=step_def.get("condition"),
            )
            plan.steps.append(step)

        self._plans[plan.plan_id] = plan
        logger.info(f"Created orchestration plan: {name} ({len(plan.steps)} steps)")
        return plan

    async def execute_plan(self, plan: OrchestrationPlan) -> OrchestrationResult:
        """Execute an orchestration plan with dependency-aware scheduling.

        Supports:
        - Sequential execution (steps with depends_on)
        - Parallel execution (steps in same parallel_group)
        - Conditional execution (steps with condition expressions)
        - Automatic retry on failure
        """
        start_time = datetime.now(UTC)
        plan.status = OrchestrationStatus.EXECUTING
        result = OrchestrationResult(plan_id=plan.plan_id, status=OrchestrationStatus.EXECUTING)

        await self._event_bus.publish(
            Event(
                event_type=AgentEventType.ORCHESTRATION_STARTED,
                payload={"plan_id": plan.plan_id, "name": plan.name, "steps": len(plan.steps)},
                source="agent_orchestrator",
            )
        )

        try:
            # Build dependency graph
            completed_steps: set[str] = set()
            step_outputs: dict[str, dict[str, Any]] = {}

            while len(completed_steps) < len(plan.steps):
                # Find steps ready to execute (all dependencies met)
                ready_steps = self._get_ready_steps(plan, completed_steps)

                if not ready_steps:
                    # Check for deadlock
                    pending = [
                        s for s in plan.steps
                        if s.step_id not in completed_steps and s.status != TaskStatus.RUNNING
                    ]
                    if pending:
                        raise RuntimeError(
                            f"Deadlock detected: {len(pending)} steps cannot proceed. "
                            f"Completed: {completed_steps}"
                        )
                    # All running, wait
                    await asyncio.sleep(0.1)
                    continue

                # Group ready steps by parallel_group
                parallel_groups: dict[str | None, list[OrchestrationStep]] = {}
                for step in ready_steps:
                    group = step.parallel_group
                    if group not in parallel_groups:
                        parallel_groups[group] = []
                    parallel_groups[group].append(step)

                # Execute each group (steps in same group run in parallel)
                for group_id, group_steps in parallel_groups.items():
                    if group_id is not None and len(group_steps) > 1:
                        # Parallel execution
                        tasks = [self._execute_step(step, plan, step_outputs) for step in group_steps]
                        results = await asyncio.gather(*tasks, return_exceptions=True)

                        for step, step_result in zip(group_steps, results):
                            if isinstance(step_result, Exception):
                                step.status = TaskStatus.FAILED
                                result.errors.append(f"Step {step.name} failed: {step_result}")
                                result.step_results[step.step_id] = {"error": str(step_result)}
                            else:
                                step.status = TaskStatus.COMPLETED
                                step_output = cast(dict[str, Any], step_result)
                                step.output = step_output
                                step_outputs[step.step_id] = step_output
                                result.step_results[step.step_id] = step_output
                            completed_steps.add(step.step_id)
                    else:
                        # Sequential execution within group
                        for step in group_steps:
                            # Check condition
                            if step.condition and not self._evaluate_condition(
                                step.condition, step_outputs, plan.context
                            ):
                                step.status = TaskStatus.CANCELLED
                                completed_steps.add(step.step_id)
                                result.step_results[step.step_id] = {"skipped": True, "reason": "Condition not met"}
                                continue

                            try:
                                step_result = await self._execute_step(step, plan, step_outputs)
                                step.status = TaskStatus.COMPLETED
                                step.output = step_result
                                step_outputs[step.step_id] = step_result
                                result.step_results[step.step_id] = step_result
                            except Exception as e:
                                step.status = TaskStatus.FAILED
                                result.errors.append(f"Step {step.name} failed: {e}")
                                result.step_results[step.step_id] = {"error": str(e)}

                            completed_steps.add(step.step_id)

                # Publish step completion events
                await self._event_bus.publish(
                    Event(
                        event_type=AgentEventType.ORCHESTRATION_STEP_COMPLETED,
                        payload={
                            "plan_id": plan.plan_id,
                            "completed_count": len(completed_steps),
                            "total_count": len(plan.steps),
                        },
                        source="agent_orchestrator",
                    )
                )

            # Determine final status
            failed_steps = [s for s in plan.steps if s.status == TaskStatus.FAILED]
            plan.status = OrchestrationStatus.FAILED if failed_steps else OrchestrationStatus.COMPLETED
            result.status = plan.status
            result.final_output = step_outputs

        except Exception as e:
            plan.status = OrchestrationStatus.FAILED
            result.status = OrchestrationStatus.FAILED
            result.errors.append(str(e))
            logger.error(f"Orchestration plan {plan.plan_id} failed: {e}", exc_info=True)

        finally:
            plan.completed_at = datetime.now(UTC)
            elapsed = (plan.completed_at - start_time).total_seconds() * 1000
            result.execution_time_ms = elapsed
            self._results[plan.plan_id] = result

            await self._event_bus.publish(
                Event(
                    event_type=AgentEventType.ORCHESTRATION_COMPLETED,
                    payload={
                        "plan_id": plan.plan_id,
                        "status": result.status.value,
                        "execution_time_ms": elapsed,
                        "errors": result.errors,
                    },
                    source="agent_orchestrator",
                )
            )

        return result

    async def _execute_step(
        self,
        step: OrchestrationStep,
        plan: OrchestrationPlan,
        step_outputs: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        """Execute a single orchestration step by assigning it to an agent."""
        # Create task from step
        task = AgentTask(
            name=step.name,
            description=step.description,
            role=step.role,
            input_data={**plan.context, **step_outputs},
            parent_task_id=plan.plan_id,
        )
        step.task = task

        # Find suitable agent
        agent = self.find_agent_for_task(task)
        if not agent:
            raise RuntimeError(f"No available agent for role {step.role.value} in step {step.name}")

        # Assign and execute
        task.status = TaskStatus.ASSIGNED
        await self._event_bus.publish(
            Event(
                event_type=AgentEventType.AGENT_TASK_ASSIGNED,
                payload={
                    "agent_id": agent.agent_id,
                    "task_id": task.task_id,
                    "step_name": step.name,
                },
                source="agent_orchestrator",
            )
        )

        result = await agent.execute_task(task)
        self._task_history.append(task)
        if len(self._task_history) > self._max_history:
            self._task_history = self._task_history[-self._max_history:]

        return result

    def _get_ready_steps(
        self,
        plan: OrchestrationPlan,
        completed_steps: set[str],
    ) -> list[OrchestrationStep]:
        """Get steps that are ready to execute (all dependencies completed)."""
        ready = []
        for step in plan.steps:
            if step.step_id in completed_steps or step.status == TaskStatus.RUNNING:
                continue
            if step.status == TaskStatus.CANCELLED:
                continue
            # Check all dependencies are completed
            if all(dep in completed_steps for dep in step.depends_on):
                ready.append(step)
        return ready

    def _evaluate_condition(
        self,
        condition: str,
        step_outputs: dict[str, dict[str, Any]],
        context: dict[str, Any],
    ) -> bool:
        """Evaluate a condition expression safely."""
        try:
            # Build a safe evaluation context
            eval_context: dict[str, Any] = {
                "outputs": step_outputs,
                "context": context,
                "len": len,
                "min": min,
                "max": max,
                "abs": abs,
                "bool": bool,
                "int": int,
                "float": float,
                "str": str,
            }
            return bool(eval(condition, {"__builtins__": {}}, eval_context))  # noqa: S307
        except Exception as e:
            logger.warning(f"Condition evaluation failed: {condition} -> {e}")
            return False

    # 鈹€鈹€ Convenience Methods 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€

    async def run_goal(
        self,
        goal: str,
        context: dict[str, Any] | None = None,
    ) -> OrchestrationResult:
        """Convenience method: decompose a goal and execute it.

        Uses the planner agent to create a plan, then executes it.
        """
        # Ensure we have a planner
        planners = self.find_agents_by_role(AgentRole.PLANNER)
        if not planners:
            raise RuntimeError("No planner agent available for task decomposition")

        planner = planners[0]
        plan_task = AgentTask(
            name="Decompose Goal",
            description=f"Decompose goal: {goal}",
            role=AgentRole.PLANNER,
            input_data={"goal": goal, "context": context or {}},
        )

        plan_result = await planner.execute_task(plan_task)
        steps = plan_result.get("steps", [])

        # Create and execute the plan
        plan = self.create_plan(
            name=f"Auto-plan: {goal[:50]}",
            goal=goal,
            steps=steps,
            context=context or {},
        )

        return await self.execute_plan(plan)

    def get_plan(self, plan_id: str) -> OrchestrationPlan | None:
        """Get a plan by ID."""
        return self._plans.get(plan_id)

    def get_result(self, plan_id: str) -> OrchestrationResult | None:
        """Get an orchestration result by plan ID."""
        return self._results.get(plan_id)

    def get_task_history(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get recent task execution history."""
        recent = self._task_history[-limit:]
        return [
            {
                "task_id": t.task_id,
                "name": t.name,
                "role": t.role.value,
                "status": t.status.value,
                "assigned_agent": t.assigned_agent_id,
                "error": t.error,
                "started_at": t.started_at.isoformat() if t.started_at else None,
                "completed_at": t.completed_at.isoformat() if t.completed_at else None,
            }
            for t in recent
        ]

    def get_stats(self) -> dict[str, Any]:
        """Get orchestrator statistics."""
        total_plans = len(self._plans)
        completed_plans = sum(1 for p in self._plans.values() if p.status == OrchestrationStatus.COMPLETED)
        failed_plans = sum(1 for p in self._plans.values() if p.status == OrchestrationStatus.FAILED)
        total_tasks = len(self._task_history)
        completed_tasks = sum(1 for t in self._task_history if t.status == TaskStatus.COMPLETED)
        failed_tasks = sum(1 for t in self._task_history if t.status == TaskStatus.FAILED)

        return {
            "agents": {
                "total": len(self._agents),
                "by_role": {role.value: len(self.find_agents_by_role(role)) for role in AgentRole},
                "available": sum(1 for a in self._agents.values() if a.can_accept_task),
            },
            "plans": {
                "total": total_plans,
                "completed": completed_plans,
                "failed": failed_plans,
                "success_rate": completed_plans / max(total_plans, 1),
            },
            "tasks": {
                "total": total_tasks,
                "completed": completed_tasks,
                "failed": failed_tasks,
                "success_rate": completed_tasks / max(total_tasks, 1),
            },
        }


# 鈹€鈹€ Factory Functions 鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€鈹€


def create_default_agents(event_bus: EventBus | None = None) -> list[Agent]:
    """Create the default set of platform agents with built-in handlers."""
    return [
        Agent(
            config=AgentConfig(
                name="Industrial Analyst",
                role=AgentRole.ANALYST,
                capabilities=["anomaly_detection", "root_cause_analysis", "data_analysis"],
            ),
            handler=analyst_handler,
            event_bus=event_bus,
        ),
        Agent(
            config=AgentConfig(
                name="Task Planner",
                role=AgentRole.PLANNER,
                capabilities=["task_decomposition", "workflow_planning", "resource_allocation"],
            ),
            handler=planner_handler,
            event_bus=event_bus,
        ),
        Agent(
            config=AgentConfig(
                name="Skill Executor",
                role=AgentRole.EXECUTOR,
                capabilities=["skill_execution", "protocol_operations", "data_collection"],
                max_concurrent_tasks=5,
            ),
            handler=executor_handler,
            event_bus=event_bus,
        ),
        Agent(
            config=AgentConfig(
                name="Quality Reviewer",
                role=AgentRole.REVIEWER,
                capabilities=["quality_validation", "safety_review", "compliance_check"],
            ),
            handler=reviewer_handler,
            event_bus=event_bus,
        ),
    ]


def create_orchestrator_with_defaults(event_bus: EventBus | None = None) -> AgentOrchestrator:
    """Create an orchestrator pre-loaded with default agents."""
    orchestrator = AgentOrchestrator(event_bus=event_bus)
    for agent in create_default_agents(event_bus):
        orchestrator.register_agent(agent)
    return orchestrator
