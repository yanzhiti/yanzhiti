# -*- coding: utf-8 -*-
"""Plan-Execute-Verify Agent Loop

Based on Claude Code's core workflow:
1. Plan: Understand requirements and create execution plan
2. Execute: Execute plan steps with tool calls
3. Verify: Validate results and iterate if needed

This creates a robust agent loop that can handle complex tasks
with self-correction capabilities.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class Phase(Enum):
    """Agent loop phases."""
    PLAN = "plan"
    EXECUTE = "execute"
    VERIFY = "verify"
    COMPLETE = "complete"
    ERROR = "error"


class Status(Enum):
    """Step execution status."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    SUCCESS = "success"
    FAILURE = "failure"
    RETRY = "retry"


@dataclass
class PlanStep:
    """A single step in the execution plan."""
    id: str
    description: str
    action: str  # Tool name or operation
    parameters: dict[str, Any] = field(default_factory=dict)
    status: Status = Status.PENDING
    result: Optional[Any] = None
    error: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3


@dataclass
class ExecutionPlan:
    """Execution plan with steps."""
    original_request: str
    steps: list[PlanStep]
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    current_step_index: int = 0


@dataclass
class VerificationResult:
    """Result of verification phase."""
    is_valid: bool
    issues: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    needs_retry: bool = False
    retry_steps: list[str] = field(default_factory=list)


class PlanExecuteVerifyAgent:
    """Agent implementing Plan-Execute-Verify loop.
    
    This agent follows Claude Code's workflow:
    1. Plan: Analyze request and create step-by-step plan
    2. Execute: Execute each step with available tools
    3. Verify: Check results and determine if retry needed
    4. Iterate: Repeat until successful or max retries reached
    """
    
    def __init__(
        self,
        max_iterations: int = 5,
        enable_reflection: bool = True,
    ):
        """Initialize the agent.
        
        Args:
            max_iterations: Maximum number of plan-execute-verify cycles
            enable_reflection: Whether to enable self-reflection
        """
        self.max_iterations = max_iterations
        self.enable_reflection = enable_reflection
        self.current_plan: Optional[ExecutionPlan] = None
        self.iteration_count = 0
        self.phase = Phase.PLAN
        
        # Callbacks for observation
        self.on_plan_created: Optional[Callable[[ExecutionPlan], None]] = None
        self.on_step_executed: Optional[Callable[[PlanStep], None]] = None
        self.on_verification: Optional[Callable[[VerificationResult], None]] = None
    
    def run(
        self,
        request: str,
        tools: dict[str, Callable],
        context: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Run the Plan-Execute-Verify loop.
        
        Args:
            request: User request
            tools: Available tools dictionary
            context: Optional context information
            
        Returns:
            Execution result
        """
        context = context or {}
        
        for iteration in range(self.max_iterations):
            self.iteration_count = iteration + 1
            logger.info(f"Starting iteration {self.iteration_count}")
            
            # Phase 1: Plan
            if iteration == 0 or self.phase == Phase.PLAN:
                self.phase = Phase.PLAN
                plan = self._create_plan(request, context)
                self.current_plan = plan
                
                if self.on_plan_created:
                    self.on_plan_created(plan)
                
                logger.info(f"Created plan with {len(plan.steps)} steps")
            
            # Phase 2: Execute
            self.phase = Phase.EXECUTE
            execution_success = self._execute_plan(tools)
            
            if not execution_success:
                logger.warning("Execution failed, moving to verification")
            
            # Phase 3: Verify
            self.phase = Phase.VERIFY
            verification = self._verify_results()
            
            if self.on_verification:
                self.on_verification(verification)
            
            if verification.is_valid:
                self.phase = Phase.COMPLETE
                logger.info("Verification passed, task complete")
                return {
                    "success": True,
                    "plan": self.current_plan,
                    "iterations": self.iteration_count,
                    "result": self._compile_results(),
                }
            
            # Need to retry
            if verification.needs_retry and iteration < self.max_iterations - 1:
                logger.info(f"Retry needed for steps: {verification.retry_steps}")
                self._prepare_retry(verification.retry_steps)
                self.phase = Phase.PLAN
            else:
                logger.error("Max iterations reached or cannot retry")
                self.phase = Phase.ERROR
                return {
                    "success": False,
                    "plan": self.current_plan,
                    "iterations": self.iteration_count,
                    "error": "Max iterations reached or verification failed",
                    "verification": verification,
                }
        
        return {
            "success": False,
            "error": "Max iterations exceeded",
            "plan": self.current_plan,
        }
    
    def _create_plan(
        self,
        request: str,
        context: dict[str, Any],
    ) -> ExecutionPlan:
        """Create execution plan from request.
        
        Args:
            request: User request
            context: Context information
            
        Returns:
            Execution plan
        """
        # Use TaskPlanner for initial decomposition
        from .task_planner import get_task_planner
        
        planner = get_task_planner()
        task_plan = planner.create_plan(request)
        
        # Convert to execution steps
        steps = []
        for i, subtask in enumerate(task_plan.steps, 1):
            step = PlanStep(
                id=f"step_{i}",
                description=subtask.description,
                action=self._determine_action(subtask.description),
                parameters={"task": subtask.description},
            )
            steps.append(step)
        
        return ExecutionPlan(
            original_request=request,
            steps=steps,
        )
    
    def _determine_action(self, description: str) -> str:
        """Determine which tool/action to use for a step.
        
        Args:
            description: Step description
            
        Returns:
            Action name
        """
        description_lower = description.lower()
        
        # Simple keyword matching for action selection
        if any(word in description_lower for word in ["文件", "file", "read", "write"]):
            return "file_operation"
        elif any(word in description_lower for word in ["代码", "code", "programming"]):
            return "code_generation"
        elif any(word in description_lower for word in ["搜索", "search", "查询"]):
            return "web_search"
        elif any(word in description_lower for word in ["分析", "analyze", "数据"]):
            return "data_analysis"
        else:
            return "general_task"
    
    def _execute_plan(self, tools: dict[str, Callable]) -> bool:
        """Execute all steps in the plan.
        
        Args:
            tools: Available tools
            
        Returns:
            True if all steps executed successfully
        """
        if not self.current_plan:
            return False
        
        for step in self.current_plan.steps:
            if step.status in [Status.SUCCESS, Status.FAILURE]:
                continue  # Skip already processed steps
            
            step.status = Status.IN_PROGRESS
            
            try:
                # Get the appropriate tool
                tool = tools.get(step.action)
                if not tool:
                    # Try to use a general tool
                    tool = tools.get("general_task")
                
                if tool:
                    # Execute the tool
                    result = tool(**step.parameters)
                    step.result = result
                    step.status = Status.SUCCESS
                    logger.info(f"Step {step.id} completed successfully")
                else:
                    step.error = f"No tool available for action: {step.action}"
                    step.status = Status.FAILURE
                    logger.error(f"Step {step.id} failed: {step.error}")
                
            except Exception as e:
                step.error = str(e)
                step.status = Status.FAILURE
                step.retry_count += 1
                logger.error(f"Step {step.id} failed with error: {e}")
            
            if self.on_step_executed:
                self.on_step_executed(step)
        
        # Check if all steps succeeded
        all_success = all(step.status == Status.SUCCESS for step in self.current_plan.steps)
        return all_success
    
    def _verify_results(self) -> VerificationResult:
        """Verify execution results.
        
        Returns:
            Verification result
        """
        if not self.current_plan:
            return VerificationResult(is_valid=False, issues=["No plan to verify"])
        
        issues = []
        suggestions = []
        retry_steps = []
        
        for step in self.current_plan.steps:
            if step.status == Status.FAILURE:
                issues.append(f"Step {step.id} failed: {step.error}")
                
                if step.retry_count < step.max_retries:
                    retry_steps.append(step.id)
                    suggestions.append(f"Retry step {step.id}")
                else:
                    suggestions.append(f"Consider alternative approach for step {step.id}")
            
            elif step.status == Status.SUCCESS:
                # Check if result is valid
                if step.result is None:
                    issues.append(f"Step {step.id} returned None")
                    retry_steps.append(step.id)
        
        is_valid = len(issues) == 0
        needs_retry = len(retry_steps) > 0
        
        # Self-reflection if enabled
        if self.enable_reflection and not is_valid:
            reflection_suggestions = self._reflect_on_issues(issues)
            suggestions.extend(reflection_suggestions)
        
        return VerificationResult(
            is_valid=is_valid,
            issues=issues,
            suggestions=suggestions,
            needs_retry=needs_retry,
            retry_steps=retry_steps,
        )
    
    def _reflect_on_issues(self, issues: list[str]) -> list[str]:
        """Reflect on issues and suggest improvements.
        
        Args:
            issues: List of issues
            
        Returns:
            Suggestions for improvement
        """
        suggestions = []
        
        for issue in issues:
            if "failed" in issue.lower():
                suggestions.append("Consider breaking down the step into smaller sub-steps")
            if "timeout" in issue.lower():
                suggestions.append("Consider using async execution or increasing timeout")
            if "not found" in issue.lower():
                suggestions.append("Verify input parameters and resource availability")
        
        return suggestions
    
    def _prepare_retry(self, retry_steps: list[str]):
        """Prepare steps for retry.
        
        Args:
            retry_steps: List of step IDs to retry
        """
        if not self.current_plan:
            return
        
        for step in self.current_plan.steps:
            if step.id in retry_steps:
                step.status = Status.RETRY
                step.error = None
                step.result = None
                logger.info(f"Prepared step {step.id} for retry")
    
    def _compile_results(self) -> dict[str, Any]:
        """Compile final results from all steps.
        
        Returns:
            Compiled results
        """
        if not self.current_plan:
            return {}
        
        return {
            "steps_completed": len(self.current_plan.steps),
            "steps": [
                {
                    "id": step.id,
                    "description": step.description,
                    "status": step.status.value,
                    "result": step.result,
                }
                for step in self.current_plan.steps
            ],
        }
    
    def get_status(self) -> dict[str, Any]:
        """Get current agent status.
        
        Returns:
            Status dictionary
        """
        return {
            "phase": self.phase.value,
            "iteration": self.iteration_count,
            "max_iterations": self.max_iterations,
            "plan": {
                "total_steps": len(self.current_plan.steps) if self.current_plan else 0,
                "completed_steps": sum(
                    1 for s in self.current_plan.steps if s.status == Status.SUCCESS
                ) if self.current_plan else 0,
            } if self.current_plan else None,
        }


# Global agent instance
_agent_instance: Optional[PlanExecuteVerifyAgent] = None


def get_plan_execute_agent() -> PlanExecuteVerifyAgent:
    """Get global Plan-Execute-Verify agent instance.
    
    Returns:
        PlanExecuteVerifyAgent instance
    """
    global _agent_instance
    if _agent_instance is None:
        _agent_instance = PlanExecuteVerifyAgent()
    return _agent_instance
