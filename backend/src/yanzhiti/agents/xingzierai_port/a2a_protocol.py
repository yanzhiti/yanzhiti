# -*- coding: utf-8 -*-
"""A2A Protocol - Agent-to-Agent Communication Protocol

Based on Agentic Design Patterns Chapter 15:
- Inter-agent communication standard
- Agent discovery and identification
- Task delegation and collaboration
- Message passing and state management
- Security and authentication
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Optional, List, Dict, Callable
from datetime import datetime
from enum import Enum

logger = logging.getLogger(__name__)


class A2AMessageType(Enum):
    """A2A message types."""
    TASK = "task"
    RESPONSE = "response"
    UPDATE = "update"
    CANCEL = "cancel"
    QUERY = "query"
    ANNOUNCE = "announce"


class A2ATaskState(Enum):
    """Task states in A2A protocol."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class AgentCard:
    """Agent identification card.
    
    Contains agent metadata and capabilities.
    """
    name: str
    version: str
    capabilities: List[str] = field(default_factory=list)
    skills: List[str] = field(default_factory=list)
    endpoint: Optional[str] = None
    authentication: Optional[Dict[str, Any]] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "name": self.name,
            "version": self.version,
            "capabilities": self.capabilities,
            "skills": self.skills,
            "endpoint": self.endpoint,
            "authentication": self.authentication,
            "metadata": self.metadata
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> AgentCard:
        """Create from dictionary."""
        return cls(
            name=data.get("name", "unknown"),
            version=data.get("version", "1.0.0"),
            capabilities=data.get("capabilities", []),
            skills=data.get("skills", []),
            endpoint=data.get("endpoint"),
            authentication=data.get("authentication"),
            metadata=data.get("metadata", {})
        )


@dataclass
class A2AMessage:
    """A2A protocol message."""
    message_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    message_type: A2AMessageType = A2AMessageType.TASK
    sender_id: str = ""
    recipient_id: str = ""
    task_id: Optional[str] = None
    content: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    context_id: Optional[str] = None
    parent_message_id: Optional[str] = None
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "message_id": self.message_id,
            "message_type": self.message_type.value,
            "sender_id": self.sender_id,
            "recipient_id": self.recipient_id,
            "task_id": self.task_id,
            "content": self.content,
            "timestamp": self.timestamp,
            "context_id": self.context_id,
            "parent_message_id": self.parent_message_id
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> A2AMessage:
        """Create from dictionary."""
        return cls(
            message_id=data.get("message_id", str(uuid.uuid4())),
            message_type=A2AMessageType(data.get("message_type", "task")),
            sender_id=data.get("sender_id", ""),
            recipient_id=data.get("recipient_id", ""),
            task_id=data.get("task_id"),
            content=data.get("content", {}),
            timestamp=data.get("timestamp", datetime.now().isoformat()),
            context_id=data.get("context_id"),
            parent_message_id=data.get("parent_message_id")
        )
    
    def to_json(self) -> str:
        """Convert to JSON string."""
        return json.dumps(self.to_dict(), ensure_ascii=False)
    
    @classmethod
    def from_json(cls, json_str: str) -> A2AMessage:
        """Parse from JSON string."""
        return cls.from_dict(json.loads(json_str))


@dataclass
class A2ATask:
    """A2A task definition."""
    task_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    description: str = ""
    input_data: Dict[str, Any] = field(default_factory=dict)
    state: A2ATaskState = A2ATaskState.PENDING
    assigned_to: Optional[str] = None
    created_by: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary."""
        return {
            "task_id": self.task_id,
            "description": self.description,
            "input_data": self.input_data,
            "state": self.state.value,
            "assigned_to": self.assigned_to,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "result": self.result,
            "error": self.error,
            "artifacts": self.artifacts
        }
    
    def update_state(self, new_state: A2ATaskState):
        """Update task state."""
        self.state = new_state
        self.updated_at = datetime.now().isoformat()


class A2AAgent:
    """A2A-enabled agent.
    
    Supports agent-to-agent communication and collaboration.
    """
    
    def __init__(self, agent_id: str, agent_card: AgentCard):
        self.agent_id = agent_id
        self.agent_card = agent_card
        self.message_handlers: Dict[A2AMessageType, Callable] = {}
        self.tasks: Dict[str, A2ATask] = {}
        self.peers: Dict[str, AgentCard] = {}
        self.message_history: List[A2AMessage] = []
        
        # Register default handlers
        self._register_default_handlers()
    
    def _register_default_handlers(self):
        """Register default message handlers."""
        self.register_handler(A2AMessageType.TASK, self._handle_task)
        self.register_handler(A2AMessageType.QUERY, self._handle_query)
        self.register_handler(A2AMessageType.ANNOUNCE, self._handle_announce)
    
    def register_handler(self, message_type: A2AMessageType, handler: Callable):
        """Register a message handler.
        
        Args:
            message_type: Type of message to handle
            handler: Handler function
        """
        self.message_handlers[message_type] = handler
        logger.debug(f"Registered handler for {message_type.value}")
    
    def send_message(
        self,
        recipient_id: str,
        message_type: A2AMessageType,
        content: Dict[str, Any],
        task_id: Optional[str] = None,
        context_id: Optional[str] = None
    ) -> A2AMessage:
        """Send a message to another agent.
        
        Args:
            recipient_id: Recipient agent ID
            message_type: Type of message
            content: Message content
            task_id: Optional task ID
            context_id: Optional context ID
            
        Returns:
            Sent message
        """
        message = A2AMessage(
            message_type=message_type,
            sender_id=self.agent_id,
            recipient_id=recipient_id,
            task_id=task_id,
            content=content,
            context_id=context_id
        )
        
        self.message_history.append(message)
        logger.info(f"Sent {message_type.value} message to {recipient_id}")
        
        return message
    
    def receive_message(self, message: A2AMessage) -> Optional[A2AMessage]:
        """Receive and process a message.
        
        Args:
            message: Received message
            
        Returns:
            Response message if applicable
        """
        if message.recipient_id != self.agent_id:
            logger.warning(f"Message not intended for this agent: {message.recipient_id}")
            return None
        
        self.message_history.append(message)
        logger.info(f"Received {message.message_type.value} message from {message.sender_id}")
        
        # Find handler
        handler = self.message_handlers.get(message.message_type)
        if handler:
            return handler(message)
        
        logger.warning(f"No handler for message type: {message.message_type.value}")
        return None
    
    def _handle_task(self, message: A2AMessage) -> Optional[A2AMessage]:
        """Handle task assignment."""
        task_data = message.content.get("task", {})
        
        task = A2ATask(
            task_id=task_data.get("task_id", str(uuid.uuid4())),
            description=task_data.get("description", ""),
            input_data=task_data.get("input_data", {}),
            assigned_to=self.agent_id,
            created_by=message.sender_id
        )
        
        self.tasks[task.task_id] = task
        
        # Execute task
        result = self.execute_task(task)
        
        # Send response
        return self.send_message(
            recipient_id=message.sender_id,
            message_type=A2AMessageType.RESPONSE,
            content={
                "task_id": task.task_id,
                "result": result,
                "status": "completed"
            },
            task_id=task.task_id,
            context_id=message.context_id
        )
    
    def _handle_query(self, message: A2AMessage) -> Optional[A2AMessage]:
        """Handle query message."""
        query_type = message.content.get("query_type")
        
        if query_type == "capabilities":
            return self.send_message(
                recipient_id=message.sender_id,
                message_type=A2AMessageType.RESPONSE,
                content={
                    "agent_id": self.agent_id,
                    "capabilities": self.agent_card.capabilities,
                    "skills": self.agent_card.skills
                },
                context_id=message.context_id
            )
        elif query_type == "status":
            return self.send_message(
                recipient_id=message.sender_id,
                message_type=A2AMessageType.RESPONSE,
                content={
                    "agent_id": self.agent_id,
                    "status": "active",
                    "task_count": len(self.tasks),
                    "pending_tasks": len([t for t in self.tasks.values() if t.state == A2ATaskState.PENDING])
                },
                context_id=message.context_id
            )
        
        return None
    
    def _handle_announce(self, message: A2AMessage) -> Optional[A2AMessage]:
        """Handle agent announcement."""
        agent_card_data = message.content.get("agent_card", {})
        agent_card = AgentCard.from_dict(agent_card_data)
        
        # Register peer
        self.peers[message.sender_id] = agent_card
        logger.info(f"Registered peer agent: {message.sender_id}")
        
        # Acknowledge
        return self.send_message(
            recipient_id=message.sender_id,
            message_type=A2AMessageType.RESPONSE,
            content={
                "acknowledged": True,
                "agent_id": self.agent_id
            }
        )
    
    def execute_task(self, task: A2ATask) -> Any:
        """Execute a task.
        
        Args:
            task: Task to execute
            
        Returns:
            Task result
        """
        task.update_state(A2ATaskState.IN_PROGRESS)
        
        try:
            # Execute based on task type
            task_type = task.input_data.get("type", "default")
            
            if task_type == "code_generation":
                result = self._execute_code_generation(task)
            elif task_type == "analysis":
                result = self._execute_analysis(task)
            elif task_type == "search":
                result = self._execute_search(task)
            else:
                result = {"message": f"Executed default task: {task.description}"}
            
            task.result = {"output": result}
            task.update_state(A2ATaskState.COMPLETED)
            
            return result
            
        except Exception as e:
            logger.error(f"Task execution failed: {e}")
            task.error = str(e)
            task.update_state(A2ATaskState.FAILED)
            return {"error": str(e)}
    
    def _execute_code_generation(self, task: A2ATask) -> Dict[str, Any]:
        """Execute code generation task."""
        requirements = task.input_data.get("requirements", [])
        return {
            "generated_code": f"# Generated code for: {task.description}\n",
            "language": task.input_data.get("language", "python"),
            "requirements": requirements
        }
    
    def _execute_analysis(self, task: A2ATask) -> Dict[str, Any]:
        """Execute analysis task."""
        data = task.input_data.get("data", {})
        return {
            "analysis": f"Analysis of {len(data)} items",
            "insights": ["insight_1", "insight_2"],
            "recommendations": ["recommendation_1"]
        }
    
    def _execute_search(self, task: A2ATask) -> Dict[str, Any]:
        """Execute search task."""
        query = task.input_data.get("query", "")
        return {
            "query": query,
            "results": ["result_1", "result_2", "result_3"],
            "total": 3
        }
    
    def delegate_task(
        self,
        peer_id: str,
        task_description: str,
        input_data: Dict[str, Any]
    ) -> Optional[str]:
        """Delegate a task to a peer agent.
        
        Args:
            peer_id: Peer agent ID
            task_description: Task description
            input_data: Task input data
            
        Returns:
            Task ID if delegated successfully
        """
        if peer_id not in self.peers:
            logger.error(f"Peer not found: {peer_id}")
            return None
        
        task = A2ATask(
            description=task_description,
            input_data=input_data,
            created_by=self.agent_id
        )
        
        # Send task message
        self.send_message(
            recipient_id=peer_id,
            message_type=A2AMessageType.TASK,
            content={
                "task": {
                    "task_id": task.task_id,
                    "description": task_description,
                    "input_data": input_data
                }
            },
            task_id=task.task_id
        )
        
        self.tasks[task.task_id] = task
        logger.info(f"Delegated task {task.task_id} to {peer_id}")
        
        return task.task_id
    
    def discover_peers(self, known_peers: List[str]) -> List[AgentCard]:
        """Discover and register peer agents.
        
        Args:
            known_peers: List of known peer IDs
            
        Returns:
            List of discovered peer agent cards
        """
        discovered = []
        
        for peer_id in known_peers:
            # Send announcement
            response = self.send_message(
                recipient_id=peer_id,
                message_type=A2AMessageType.ANNOUNCE,
                content={"agent_card": self.agent_card.to_dict()}
            )
            
            # In real implementation, wait for response
            # For now, simulate discovery
            discovered_peer = AgentCard(
                name=f"peer_{peer_id}",
                version="1.0.0",
                capabilities=["task_execution", "analysis"]
            )
            self.peers[peer_id] = discovered_peer
            discovered.append(discovered_peer)
        
        return discovered
    
    def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get task status.
        
        Args:
            task_id: Task ID
            
        Returns:
            Task status if found
        """
        if task_id not in self.tasks:
            return None
        
        task = self.tasks[task_id]
        return {
            "task_id": task.task_id,
            "state": task.state.value,
            "description": task.description,
            "created_at": task.created_at,
            "updated_at": task.updated_at,
            "result": task.result,
            "error": task.error
        }
    
    def get_stats(self) -> Dict[str, Any]:
        """Get agent statistics."""
        return {
            "agent_id": self.agent_id,
            "agent_name": self.agent_card.name,
            "total_tasks": len(self.tasks),
            "pending_tasks": len([t for t in self.tasks.values() if t.state == A2ATaskState.PENDING]),
            "completed_tasks": len([t for t in self.tasks.values() if t.state == A2ATaskState.COMPLETED]),
            "failed_tasks": len([t for t in self.tasks.values() if t.state == A2ATaskState.FAILED]),
            "peers": len(self.peers),
            "messages": len(self.message_history)
        }


class A2ACoordinator:
    """A2A Coordinator for managing multiple agents.
    
    Orchestrates agent collaboration and task distribution.
    """
    
    def __init__(self):
        self.agents: Dict[str, A2AAgent] = {}
        self.task_queue: List[A2ATask] = []
        self.assignments: Dict[str, str] = {}  # task_id -> agent_id
    
    def register_agent(self, agent: A2AAgent):
        """Register an agent with the coordinator."""
        self.agents[agent.agent_id] = agent
        logger.info(f"Registered agent: {agent.agent_id}")
    
    def submit_task(self, task_description: str, input_data: Dict[str, Any]) -> str:
        """Submit a task to the coordinator.
        
        Args:
            task_description: Task description
            input_data: Task input data
            
        Returns:
            Task ID
        """
        task = A2ATask(
            description=task_description,
            input_data=input_data
        )
        
        self.task_queue.append(task)
        
        # Try to assign immediately
        self._assign_task(task)
        
        return task.task_id
    
    def _assign_task(self, task: A2ATask):
        """Assign a task to an available agent."""
        # Find best agent for the task
        best_agent = self._select_agent_for_task(task)
        
        if best_agent:
            task.assigned_to = best_agent.agent_id
            self.assignments[task.task_id] = best_agent.agent_id
            
            # Delegate task
            best_agent.tasks[task.task_id] = task
            
            logger.info(f"Assigned task {task.task_id} to agent {best_agent.agent_id}")
    
    def _select_agent_for_task(self, task: A2ATask) -> Optional[A2AAgent]:
        """Select the best agent for a task."""
        # Simple selection: choose agent with fewest pending tasks
        best_agent = None
        min_pending = float('inf')
        
        for agent in self.agents.values():
            pending = len([t for t in agent.tasks.values() if t.state == A2ATaskState.PENDING])
            if pending < min_pending:
                min_pending = pending
                best_agent = agent
        
        return best_agent
    
    def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Get task status."""
        # Check if task is in queue
        for task in self.task_queue:
            if task.task_id == task_id:
                return task.to_dict()
        
        # Check assigned agents
        for agent in self.agents.values():
            if task_id in agent.tasks:
                return agent.tasks[task_id].to_dict()
        
        return None
    
    def get_all_tasks(self) -> List[Dict[str, Any]]:
        """Get all tasks."""
        all_tasks = []
        
        # Queue tasks
        for task in self.task_queue:
            all_tasks.append(task.to_dict())
        
        # Agent tasks
        for agent in self.agents.values():
            for task in agent.tasks.values():
                if task.task_id not in [t["task_id"] for t in all_tasks]:
                    all_tasks.append(task.to_dict())
        
        return all_tasks
    
    def get_stats(self) -> Dict[str, Any]:
        """Get coordinator statistics."""
        return {
            "registered_agents": len(self.agents),
            "queued_tasks": len(self.task_queue),
            "assigned_tasks": len(self.assignments),
            "agent_stats": {agent_id: agent.get_stats() for agent_id, agent in self.agents.items()}
        }


# Global instances
_coordinator_instance: Optional[A2ACoordinator] = None


def get_a2a_coordinator() -> A2ACoordinator:
    """Get global A2A coordinator instance.
    
    Returns:
        A2ACoordinator instance
    """
    global _coordinator_instance
    if _coordinator_instance is None:
        _coordinator_instance = A2ACoordinator()
    return _coordinator_instance
