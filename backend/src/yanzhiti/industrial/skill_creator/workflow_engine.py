# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Workflow Engine for visual DAG-based workflow orchestration.

Provides a visual workflow engine that supports:
- DAG-based workflow definition with React Flow compatible serialization
- Multiple node types: skill, condition, parallel, loop, subworkflow
- Conditional branching with expression evaluation
- Parallel execution with fork/join patterns
- Workflow import/export for cross-factory replication
- Template marketplace support
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from enum import StrEnum
from typing import Any, cast

from loguru import logger
from pydantic import BaseModel, Field

from src.yanzhiti.industrial.protocols.events import Event, EventBus, EventType, get_event_bus


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class NodeType(StrEnum):
    """Workflow node types."""

    SKILL = "skill"                # Execute a skill
    CONDITION = "condition"        # If/else branching
    PARALLEL = "parallel"          # Parallel gateway (fork/join)
    LOOP = "loop"                  # Loop iteration
    SUBWORKFLOW = "subworkflow"    # Nested workflow
    START = "start"                # Start node
    END = "end"                    # End node


class WorkflowStatus(StrEnum):
    """Workflow execution status."""

    DRAFT = "draft"
    PUBLISHED = "published"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"


class NodeExecutionStatus(StrEnum):
    """Node execution status within a workflow run."""

    PENDING = "pending"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
class Position(BaseModel):
    """Node position on the visual canvas (React Flow compatible)."""

    x: float = 0.0
    y: float = 0.0


class WorkflowNode(BaseModel):
    """A node in the workflow DAG 鈥?corresponds to a React Flow node."""

    node_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    node_type: NodeType = NodeType.SKILL
    label: str = ""
    skill_id: str | None = None
    skill_name: str | None = None
    position: Position = Field(default_factory=Position)
    config: dict[str, Any] = Field(default_factory=dict)
    description: str = ""
    # Condition-specific
    condition_expression: str | None = None  # e.g. "{{ anomaly_score > 0.8 }}"
    # Loop-specific
    loop_count: int | None = None
    loop_condition: str | None = None
    # Subworkflow-specific
    subworkflow_id: str | None = None
    # Metadata
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowEdge(BaseModel):
    """An edge connecting two workflow nodes 鈥?React Flow compatible."""

    edge_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    source: str = Field(description="Source node ID")
    target: str = Field(description="Target node ID")
    source_port: str = "out"
    target_port: str = "in"
    label: str | None = None
    condition: str | None = None  # Condition expression for conditional edges
    # React Flow style
    animated: bool = False
    style: dict[str, Any] = Field(default_factory=dict)


class WorkflowDefinition(BaseModel):
    """Complete workflow definition 鈥?serializable to React Flow JSON."""

    workflow_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    version: str = "1.0.0"
    status: WorkflowStatus = WorkflowStatus.DRAFT
    nodes: list[WorkflowNode] = Field(default_factory=list)
    edges: list[WorkflowEdge] = Field(default_factory=list)
    variables: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    author: str = ""
    created_at: float = Field(default_factory=time.time)
    updated_at: float = Field(default_factory=time.time)
    metadata: dict[str, Any] = Field(default_factory=dict)


class NodeExecutionResult(BaseModel):
    """Result of a single node execution within a workflow run."""

    node_id: str
    node_label: str = ""
    status: NodeExecutionStatus = NodeExecutionStatus.PENDING
    start_time: float | None = None
    end_time: float | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    error: str = ""


class WorkflowRunResult(BaseModel):
    """Result of a complete workflow execution."""

    run_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    workflow_id: str = ""
    workflow_name: str = ""
    status: WorkflowStatus = WorkflowStatus.DRAFT
    start_time: float | None = None
    end_time: float | None = None
    node_results: dict[str, NodeExecutionResult] = Field(default_factory=dict)
    variables: dict[str, Any] = Field(default_factory=dict)
    error: str = ""


class WorkflowTemplate(BaseModel):
    """A published workflow template for the marketplace."""

    template_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str = ""
    description: str = ""
    category: str = ""
    author: str = ""
    version: str = "1.0.0"
    workflow: WorkflowDefinition
    use_count: int = 0
    rating: float = 0.0
    tags: list[str] = Field(default_factory=list)
    created_at: float = Field(default_factory=time.time)


# ---------------------------------------------------------------------------
# Workflow Engine
# ---------------------------------------------------------------------------
class WorkflowEngine:
    """Visual workflow engine with DAG execution and React Flow serialization.

    Features:
    - Create, validate, and execute visual workflows
    - Support for skill, condition, parallel, loop, and subworkflow nodes
    - React Flow compatible JSON serialization
    - Cross-factory import/export
    - Template marketplace

    Usage::

        engine = WorkflowEngine()

        # Create workflow
        wf = engine.create_workflow("quality_check", description="Quality inspection pipeline")

        # Add nodes
        engine.add_node(wf, WorkflowNode(node_type=NodeType.START, label="Start"))
        engine.add_node(
            wf, WorkflowNode(node_type=NodeType.SKILL, skill_name="anomaly_detect", label="Detect Anomalies")
        )
        engine.add_node(wf, WorkflowNode(node_type=NodeType.END, label="End"))

        # Add edges
        engine.add_edge(wf, WorkflowEdge(source=start_id, target=detect_id))
        engine.add_edge(wf, WorkflowEdge(source=detect_id, target=end_id))

        # Validate and execute
        is_valid, errors = engine.validate(wf)
        result = engine.execute(wf)
    """

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self._workflows: dict[str, WorkflowDefinition] = {}
        self._runs: dict[str, WorkflowRunResult] = {}
        self._templates: dict[str, WorkflowTemplate] = {}
        self._event_bus = event_bus or get_event_bus()
        logger.info("WorkflowEngine initialized")

    # ------------------------------------------------------------------
    # Workflow CRUD
    # ------------------------------------------------------------------
    def create_workflow(
        self,
        name: str,
        description: str = "",
        variables: dict[str, Any] | None = None,
        tags: list[str] | None = None,
        author: str = "",
    ) -> WorkflowDefinition:
        """Create a new workflow definition."""
        workflow = WorkflowDefinition(
            name=name,
            description=description,
            variables=variables or {},
            tags=tags or [],
            author=author,
        )
        self._workflows[workflow.workflow_id] = workflow
        self._event_bus.publish_sync(
            Event(event_type=EventType.WORKFLOW_CREATED, payload={"workflow_id": workflow.workflow_id, "name": name})
        )
        logger.info(f"Created workflow: {name} ({workflow.workflow_id})")
        return workflow

    def get_workflow(self, workflow_id: str) -> WorkflowDefinition | None:
        """Get a workflow by ID."""
        return self._workflows.get(workflow_id)

    def list_workflows(
        self,
        status: WorkflowStatus | None = None,
        tag: str | None = None,
    ) -> list[WorkflowDefinition]:
        """List workflows with optional filters."""
        workflows = list(self._workflows.values())
        if status:
            workflows = [w for w in workflows if w.status == status]
        if tag:
            workflows = [w for w in workflows if tag in w.tags]
        return workflows

    def update_workflow(self, workflow_id: str, **kwargs: Any) -> WorkflowDefinition | None:
        """Update workflow fields."""
        workflow = self._workflows.get(workflow_id)
        if workflow is None:
            return None
        for key, value in kwargs.items():
            if hasattr(workflow, key):
                setattr(workflow, key, value)
        workflow.updated_at = time.time()
        self._event_bus.publish_sync(
            Event(
                event_type=EventType.WORKFLOW_UPDATED,
                payload={"workflow_id": workflow_id, "fields": list(kwargs.keys())},
            )
        )
        return workflow

    def delete_workflow(self, workflow_id: str) -> bool:
        """Delete a workflow."""
        if workflow_id not in self._workflows:
            return False
        del self._workflows[workflow_id]
        self._event_bus.publish_sync(
            Event(event_type=EventType.WORKFLOW_DELETED, payload={"workflow_id": workflow_id})
        )
        logger.info(f"Deleted workflow: {workflow_id}")
        return True

    # ------------------------------------------------------------------
    # Node & Edge management
    # ------------------------------------------------------------------
    def add_node(self, workflow: WorkflowDefinition, node: WorkflowNode) -> WorkflowNode:
        """Add a node to a workflow."""
        # Ensure unique node_id within workflow
        existing_ids = {n.node_id for n in workflow.nodes}
        while node.node_id in existing_ids:
            node.node_id = str(uuid.uuid4())
        workflow.nodes.append(node)
        workflow.updated_at = time.time()
        return node

    def remove_node(self, workflow: WorkflowDefinition, node_id: str) -> bool:
        """Remove a node and its connected edges."""
        workflow.nodes = [n for n in workflow.nodes if n.node_id != node_id]
        workflow.edges = [
            e for e in workflow.edges if e.source != node_id and e.target != node_id
        ]
        workflow.updated_at = time.time()
        return True

    def update_node(
        self, workflow: WorkflowDefinition, node_id: str, **kwargs: Any
    ) -> WorkflowNode | None:
        """Update a node's fields."""
        for node in workflow.nodes:
            if node.node_id == node_id:
                for key, value in kwargs.items():
                    if hasattr(node, key):
                        setattr(node, key, value)
                workflow.updated_at = time.time()
                return node
        return None

    def add_edge(self, workflow: WorkflowDefinition, edge: WorkflowEdge) -> WorkflowEdge:
        """Add an edge to a workflow."""
        # Validate source and target exist
        node_ids = {n.node_id for n in workflow.nodes}
        if edge.source not in node_ids:
            raise ValueError(f"Source node '{edge.source}' not found in workflow")
        if edge.target not in node_ids:
            raise ValueError(f"Target node '{edge.target}' not found in workflow")
        # Ensure unique edge_id
        existing_ids = {e.edge_id for e in workflow.edges}
        while edge.edge_id in existing_ids:
            edge.edge_id = str(uuid.uuid4())
        workflow.edges.append(edge)
        workflow.updated_at = time.time()
        return edge

    def remove_edge(self, workflow: WorkflowDefinition, edge_id: str) -> bool:
        """Remove an edge from a workflow."""
        workflow.edges = [e for e in workflow.edges if e.edge_id != edge_id]
        workflow.updated_at = time.time()
        return True

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def validate(self, workflow: WorkflowDefinition) -> tuple[bool, list[str]]:
        """Validate a workflow definition for correctness.

        Checks:
        - At least one START and one END node
        - No cycles in the DAG
        - All edges reference existing nodes
        - Skill nodes have skill_name or skill_id
        - Condition nodes have condition_expression
        - Loop nodes have loop_count or loop_condition
        - Subworkflow nodes have subworkflow_id
        - All non-terminal nodes have outgoing edges

        Returns:
            Tuple of (is_valid, list_of_errors).
        """
        errors = []
        node_map = {n.node_id: n for n in workflow.nodes}
        node_ids = set(node_map.keys())

        # Check for empty workflow
        if not workflow.nodes:
            errors.append("Workflow has no nodes")
            return len(errors) == 0, errors

        # Check START and END nodes
        start_nodes = [n for n in workflow.nodes if n.node_type == NodeType.START]
        end_nodes = [n for n in workflow.nodes if n.node_type == NodeType.END]
        if not start_nodes:
            errors.append("Workflow must have at least one START node")
        if not end_nodes:
            errors.append("Workflow must have at least one END node")

        # Check edges reference existing nodes
        for edge in workflow.edges:
            if edge.source not in node_ids:
                errors.append(f"Edge '{edge.edge_id}' references non-existent source '{edge.source}'")
            if edge.target not in node_ids:
                errors.append(f"Edge '{edge.edge_id}' references non-existent target '{edge.target}'")

        # Check for cycles using DFS
        adjacency = defaultdict(list)
        for edge in workflow.edges:
            adjacency[edge.source].append(edge.target)

        visited: set[str] = set()
        rec_stack: set[str] = set()

        def has_cycle(node_id: str) -> bool:
            visited.add(node_id)
            rec_stack.add(node_id)
            for neighbor in adjacency[node_id]:
                if neighbor not in visited:
                    if has_cycle(neighbor):
                        return True
                elif neighbor in rec_stack:
                    return True
            rec_stack.discard(node_id)
            return False

        for nid in node_ids:
            if nid not in visited:
                if has_cycle(nid):
                    errors.append("Workflow contains a cycle 鈥?must be a DAG")
                    break

        # Check node-specific constraints
        for node in workflow.nodes:
            if node.node_type == NodeType.SKILL:
                if not node.skill_name and not node.skill_id:
                    errors.append(f"Skill node '{node.node_id}' ({node.label}) must have skill_name or skill_id")
            elif node.node_type == NodeType.CONDITION:
                if not node.condition_expression:
                    errors.append(f"Condition node '{node.node_id}' ({node.label}) must have condition_expression")
            elif node.node_type == NodeType.LOOP:
                if not node.loop_count and not node.loop_condition:
                    errors.append(f"Loop node '{node.node_id}' ({node.label}) must have loop_count or loop_condition")
            elif node.node_type == NodeType.SUBWORKFLOW:
                if not node.subworkflow_id:
                    errors.append(f"Subworkflow node '{node.node_id}' ({node.label}) must have subworkflow_id")

        # Check disconnected nodes (no incoming edges except START)
        non_start_nodes = {n.node_id for n in workflow.nodes if n.node_type != NodeType.START}
        targets = {e.target for e in workflow.edges}
        disconnected = non_start_nodes - targets
        if disconnected:
            for nid in disconnected:
                found_node = node_map.get(nid)
                label = found_node.label if found_node else nid
                errors.append(f"Node '{nid}' ({label}) is disconnected 鈥?has no incoming edges")

        is_valid = len(errors) == 0
        if is_valid:
            workflow.status = WorkflowStatus.PUBLISHED
        logger.info(f"Workflow validation: {'PASS' if is_valid else 'FAIL'} ({len(errors)} errors)")
        return is_valid, errors

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------
    def execute(
        self,
        workflow: WorkflowDefinition,
        variables: dict[str, Any] | None = None,
        skill_executor: Any | None = None,
    ) -> WorkflowRunResult:
        """Execute a workflow by traversing the DAG in topological order.

        Args:
            workflow: The workflow definition to execute.
            variables: Optional runtime variables.
            skill_executor: Optional callable for executing skills.
                Signature: (skill_name: str, params: dict) -> dict

        Returns:
            WorkflowRunResult with execution details.
        """
        result = WorkflowRunResult(
            workflow_id=workflow.workflow_id,
            workflow_name=workflow.name,
            variables=variables or dict(workflow.variables),
        )
        result.start_time = time.time()
        result.status = WorkflowStatus.RUNNING

        # Build adjacency and in-degree
        node_map = {n.node_id: n for n in workflow.nodes}
        adjacency: dict[str, list[str]] = defaultdict(list)
        in_degree: dict[str, int] = defaultdict(int)

        for node in workflow.nodes:
            in_degree.setdefault(node.node_id, 0)

        for edge in workflow.edges:
            adjacency[edge.source].append(edge.target)
            in_degree[edge.target] += 1

        # Initialize node results
        for node in workflow.nodes:
            result.node_results[node.node_id] = NodeExecutionResult(
                node_id=node.node_id,
                node_label=node.label,
            )

        # Topological sort (Kahn's algorithm) with conditional execution
        queue: list[str] = [nid for nid, deg in in_degree.items() if deg == 0]
        execution_order: list[str] = []

        while queue:
            # Process nodes in current level (support parallel execution)
            current_level = list(queue)
            queue.clear()

            for node_id in current_level:
                execution_order.append(node_id)
                current_node = node_map.get(node_id)
                if current_node is None:
                    continue

                node_result = result.node_results[node_id]
                node_result.status = NodeExecutionStatus.RUNNING
                node_result.start_time = time.time()

                try:
                    output = self._execute_node(
                        node=current_node,
                        context=result.variables,
                        skill_executor=skill_executor,
                    )
                    node_result.output = output
                    node_result.status = NodeExecutionStatus.SUCCESS

                    # Update workflow variables with node output
                    if output:
                        result.variables.update(output)

                    # Handle conditional edges
                    for neighbor_id in adjacency[node_id]:
                        found_edge = self._find_edge(workflow, node_id, neighbor_id)
                        if found_edge and found_edge.condition:
                            if not self._evaluate_condition(found_edge.condition, result.variables):
                                # Skip this neighbor 鈥?mark edge condition as not met
                                continue
                        in_degree[neighbor_id] -= 1
                        if in_degree[neighbor_id] == 0:
                            queue.append(neighbor_id)

                except Exception as e:
                    node_result.status = NodeExecutionStatus.FAILED
                    node_result.error = str(e)
                    result.status = WorkflowStatus.FAILED
                    result.error = f"Node '{current_node.label}' failed: {e}"
                    logger.error(f"Workflow node '{current_node.label}' failed: {e}")
                    break

                finally:
                    node_result.end_time = time.time()

            # Check if we broke out due to failure
            if result.status == WorkflowStatus.FAILED:
                break

        # Mark remaining nodes as skipped
        for nid, nr in result.node_results.items():
            if nr.status == NodeExecutionStatus.PENDING:
                nr.status = NodeExecutionStatus.SKIPPED

        result.end_time = time.time()
        if result.status == WorkflowStatus.RUNNING:
            result.status = WorkflowStatus.SUCCESS

        self._runs[result.run_id] = result
        self._event_bus.publish_sync(
            Event(
                event_type=EventType.WORKFLOW_EXECUTED,
                payload={
                    "workflow_id": workflow.workflow_id,
                    "run_id": result.run_id,
                    "status": result.status.value,
                },
            )
        )
        logger.info(
            f"Workflow '{workflow.name}' executed: {result.status.value} "
            f"({result.end_time - result.start_time:.2f}s)"
        )
        return result

    def _execute_node(
        self,
        node: WorkflowNode,
        context: dict[str, Any],
        skill_executor: Any | None = None,
    ) -> dict[str, Any]:
        """Execute a single workflow node."""
        if node.node_type == NodeType.START:
            return {}
        elif node.node_type == NodeType.END:
            return {}
        elif node.node_type == NodeType.SKILL:
            return self._execute_skill_node(node, context, skill_executor)
        elif node.node_type == NodeType.CONDITION:
            return self._execute_condition_node(node, context)
        elif node.node_type == NodeType.PARALLEL:
            return {}  # Parallel gateway 鈥?routing handled by edges
        elif node.node_type == NodeType.LOOP:
            return self._execute_loop_node(node, context, skill_executor)
        elif node.node_type == NodeType.SUBWORKFLOW:
            return self._execute_subworkflow_node(node, context)
        else:
            logger.warning(f"Unknown node type: {node.node_type}")
            return {}

    def _execute_skill_node(
        self,
        node: WorkflowNode,
        context: dict[str, Any],
        skill_executor: Any | None = None,
    ) -> dict[str, Any]:
        """Execute a skill node."""
        if skill_executor is None:
            # Default: try to use SkillBuilder
            from src.yanzhiti.industrial.skill_creator import SkillBuilder

            builder = SkillBuilder()
            skill = None
            if node.skill_id:
                skill = builder.get_skill(node.skill_id)
            elif node.skill_name:
                skill = builder.get_skill_by_name(node.skill_name)

            if skill is None:
                raise ValueError(f"Skill not found: {node.skill_id or node.skill_name}")

            # Merge node config with context variables
            params = dict(node.config)
            for key, value in params.items():
                if isinstance(value, str) and value.startswith("{{") and value.endswith("}}"):
                    var_name = value[2:-2].strip()
                    params[key] = context.get(var_name, value)

            code = builder.generate_code(skill, params)
            return {"code": code, "skill_name": skill.name, "status": "generated"}

        return cast(dict[str, Any], skill_executor(node.skill_name or node.skill_id or "", node.config))

    def _execute_condition_node(
        self, node: WorkflowNode, context: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute a condition node 鈥?evaluate expression and return result."""
        if node.condition_expression:
            result = self._evaluate_condition(node.condition_expression, context)
            return {"condition_result": result}
        return {}

    def _execute_loop_node(
        self,
        node: WorkflowNode,
        context: dict[str, Any],
        skill_executor: Any | None = None,
    ) -> dict[str, Any]:
        """Execute a loop node."""
        iterations = node.loop_count or 0
        if node.loop_condition:
            # Condition-based loop 鈥?evaluate until condition is false
            iterations = 0
            max_iterations = 1000  # Safety limit
            while iterations < max_iterations:
                if not self._evaluate_condition(node.loop_condition, context):
                    break
                if node.skill_name:
                    self._execute_skill_node(node, context, skill_executor)
                iterations += 1
        return {"iterations": iterations}

    def _execute_subworkflow_node(
        self, node: WorkflowNode, context: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute a subworkflow node."""
        if node.subworkflow_id and node.subworkflow_id in self._workflows:
            sub_wf = self._workflows[node.subworkflow_id]
            sub_result = self.execute(sub_wf, variables=context)
            return {"subworkflow_status": sub_result.status.value, "output": sub_result.variables}
        return {}

    def _find_edge(
        self, workflow: WorkflowDefinition, source: str, target: str
    ) -> WorkflowEdge | None:
        """Find an edge between two nodes."""
        for edge in workflow.edges:
            if edge.source == source and edge.target == target:
                return edge
        return None

    def _evaluate_condition(self, condition: str, variables: dict[str, Any]) -> bool:
        """Evaluate a condition expression with variable substitution.

        Supports Jinja2-style expressions like {{ anomaly_score > 0.8 }}.
        """
        # Strip {{ }} wrapper if present
        expr = condition.strip()
        if expr.startswith("{{") and expr.endswith("}}"):
            expr = expr[2:-2].strip()

        # Substitute variables
        try:
            # Simple variable substitution: replace var names with values
            import re

            def replace_var(match: re.Match) -> str:
                var_name = match.group(1)
                value = variables.get(var_name)
                if value is None:
                    return "None"
                return repr(value)

            expr = re.sub(r"([a-zA-Z_][a-zA-Z0-9_]*)", replace_var, expr)

            # Safe eval with restricted builtins
            allowed_names = {"True": True, "False": False, "None": None}
            result = eval(expr, {"__builtins__": {}}, allowed_names)  # noqa: S307
            return bool(result)
        except Exception as e:
            logger.warning(f"Condition evaluation failed for '{condition}': {e}")
            return False

    # ------------------------------------------------------------------
    # Run history
    # ------------------------------------------------------------------
    def get_run(self, run_id: str) -> WorkflowRunResult | None:
        """Get a workflow run result by ID."""
        return self._runs.get(run_id)

    def list_runs(
        self, workflow_id: str | None = None, limit: int = 50
    ) -> list[WorkflowRunResult]:
        """List workflow run results."""
        runs = list(self._runs.values())
        if workflow_id:
            runs = [r for r in runs if r.workflow_id == workflow_id]
        runs.sort(key=lambda r: r.start_time or 0, reverse=True)
        return runs[:limit]

    # ------------------------------------------------------------------
    # React Flow serialization
    # ------------------------------------------------------------------
    def to_react_flow(self, workflow: WorkflowDefinition) -> dict[str, Any]:
        """Export workflow to React Flow compatible JSON.

        Returns a dict with 'nodes' and 'edges' arrays that can be
        directly consumed by React Flow's <ReactFlow> component.
        """
        rf_nodes = []
        for node in workflow.nodes:
            rf_node: dict[str, Any] = {
                "id": node.node_id,
                "type": node.node_type.value,
                "position": {"x": node.position.x, "y": node.position.y},
                "data": {
                    "label": node.label,
                    "skillId": node.skill_id,
                    "skillName": node.skill_name,
                    "config": node.config,
                    "description": node.description,
                    "conditionExpression": node.condition_expression,
                    "loopCount": node.loop_count,
                    "loopCondition": node.loop_condition,
                    "subworkflowId": node.subworkflow_id,
                },
            }
            rf_nodes.append(rf_node)

        rf_edges = []
        for edge in workflow.edges:
            rf_edge: dict[str, Any] = {
                "id": edge.edge_id,
                "source": edge.source,
                "target": edge.target,
                "sourceHandle": edge.source_port,
                "targetHandle": edge.target_port,
                "label": edge.label,
                "animated": edge.animated,
                "style": edge.style,
            }
            if edge.condition:
                rf_edge["data"] = {"condition": edge.condition}
            rf_edges.append(rf_edge)

        return {
            "nodes": rf_nodes,
            "edges": rf_edges,
            "variables": workflow.variables,
            "metadata": {
                "workflowId": workflow.workflow_id,
                "name": workflow.name,
                "description": workflow.description,
                "version": workflow.version,
                "tags": workflow.tags,
                "author": workflow.author,
            },
        }

    def from_react_flow(self, rf_data: dict[str, Any]) -> WorkflowDefinition:
        """Import workflow from React Flow JSON.

        Args:
            rf_data: Dict with 'nodes', 'edges', and optional 'variables'/'metadata'.

        Returns:
            WorkflowDefinition reconstructed from React Flow data.
        """
        nodes = []
        for rf_node in rf_data.get("nodes", []):
            data = rf_node.get("data", {})
            pos = rf_node.get("position", {})
            node = WorkflowNode(
                node_id=rf_node["id"],
                node_type=NodeType(rf_node.get("type", "skill")),
                label=data.get("label", ""),
                skill_id=data.get("skillId"),
                skill_name=data.get("skillName"),
                position=Position(x=pos.get("x", 0), y=pos.get("y", 0)),
                config=data.get("config", {}),
                description=data.get("description", ""),
                condition_expression=data.get("conditionExpression"),
                loop_count=data.get("loopCount"),
                loop_condition=data.get("loopCondition"),
                subworkflow_id=data.get("subworkflowId"),
            )
            nodes.append(node)

        edges = []
        for rf_edge in rf_data.get("edges", []):
            edge_data = rf_edge.get("data", {})
            edge = WorkflowEdge(
                edge_id=rf_edge["id"],
                source=rf_edge["source"],
                target=rf_edge["target"],
                source_port=rf_edge.get("sourceHandle", "out"),
                target_port=rf_edge.get("targetHandle", "in"),
                label=rf_edge.get("label"),
                condition=edge_data.get("condition"),
                animated=rf_edge.get("animated", False),
                style=rf_edge.get("style", {}),
            )
            edges.append(edge)

        metadata = rf_data.get("metadata", {})
        workflow = WorkflowDefinition(
            workflow_id=metadata.get("workflowId", str(uuid.uuid4())),
            name=metadata.get("name", ""),
            description=metadata.get("description", ""),
            version=metadata.get("version", "1.0.0"),
            nodes=nodes,
            edges=edges,
            variables=rf_data.get("variables", {}),
            tags=metadata.get("tags", []),
            author=metadata.get("author", ""),
        )
        return workflow

    # ------------------------------------------------------------------
    # Import/Export for cross-factory replication
    # ------------------------------------------------------------------
    def export_workflow(self, workflow: WorkflowDefinition) -> str:
        """Export workflow to JSON string for cross-factory replication."""
        return workflow.model_dump_json(indent=2)

    def import_workflow(self, json_str: str) -> WorkflowDefinition:
        """Import workflow from JSON string."""
        workflow = WorkflowDefinition.model_validate_json(json_str)
        # Assign new workflow_id to avoid conflicts
        workflow.workflow_id = str(uuid.uuid4())
        workflow.status = WorkflowStatus.DRAFT
        self._workflows[workflow.workflow_id] = workflow
        self._event_bus.publish_sync(
            Event(
                event_type=EventType.WORKFLOW_IMPORTED,
                payload={"workflow_id": workflow.workflow_id, "name": workflow.name},
            )
        )
        logger.info(f"Imported workflow: {workflow.name} ({workflow.workflow_id})")
        return workflow

    # ------------------------------------------------------------------
    # Template marketplace
    # ------------------------------------------------------------------
    def publish_template(
        self,
        workflow: WorkflowDefinition,
        category: str = "",
        tags: list[str] | None = None,
    ) -> WorkflowTemplate:
        """Publish a workflow as a template for the marketplace."""
        template = WorkflowTemplate(
            name=workflow.name,
            description=workflow.description,
            category=category,
            author=workflow.author,
            version=workflow.version,
            workflow=workflow,
            tags=tags or workflow.tags,
        )
        self._templates[template.template_id] = template
        self._event_bus.publish_sync(
            Event(
                event_type=EventType.WORKFLOW_TEMPLATE_PUBLISHED,
                payload={"template_id": template.template_id, "name": template.name},
            )
        )
        logger.info(f"Published workflow template: {template.name}")
        return template

    def list_templates(
        self, category: str | None = None, tag: str | None = None
    ) -> list[WorkflowTemplate]:
        """List available workflow templates."""
        templates = list(self._templates.values())
        if category:
            templates = [t for t in templates if t.category == category]
        if tag:
            templates = [t for t in templates if tag in t.tags]
        return templates

    def get_template(self, template_id: str) -> WorkflowTemplate | None:
        """Get a template by ID."""
        return self._templates.get(template_id)

    def instantiate_from_template(
        self,
        template_id: str,
        name: str | None = None,
        variables: dict[str, Any] | None = None,
    ) -> WorkflowDefinition | None:
        """Create a workflow from a template."""
        template = self._templates.get(template_id)
        if template is None:
            return None
        # Deep copy the workflow definition
        workflow = WorkflowDefinition.model_validate(template.workflow.model_dump())
        workflow.workflow_id = str(uuid.uuid4())
        workflow.name = name or f"{template.name} (copy)"
        workflow.status = WorkflowStatus.DRAFT
        if variables:
            workflow.variables.update(variables)
        self._workflows[workflow.workflow_id] = workflow
        template.use_count += 1
        logger.info(f"Instantiated workflow from template: {workflow.name}")
        return workflow

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        """Get workflow engine statistics."""
        return {
            "total_workflows": len(self._workflows),
            "total_runs": len(self._runs),
            "total_templates": len(self._templates),
            "workflows_by_status": {
                status.value: sum(1 for w in self._workflows.values() if w.status == status)
                for status in WorkflowStatus
            },
        }
