# -*- coding: utf-8 -*-
"""A2A模块升级 — 对齐A2A v1.0七态 + AAP JWT + agent:// URI.

驱动来源：R5 A2A v1.0 + AAP + agent:// URI
核心价值：MCP+A2A是事实标准，必须全面拥抱

A2A v1.0 七态模型：
submitted → working → input-required → completed / failed / canceled → rejected

AAP 5个JWT声明：
agent / capabilities / task / delegation / oversight

agent:// URI：
agent://{host}/{agent_id}?task={task_id}
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional
from urllib.parse import urlencode

logger = logging.getLogger(__name__)


class A2ATaskState(str, Enum):
    """A2A v1.0 七态模型 — 对齐行业标准."""
    SUBMITTED = "submitted"
    WORKING = "working"
    INPUT_REQUIRED = "input-required"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELED = "canceled"
    REJECTED = "rejected"


@dataclass
class AAPClaims:
    """AAP (Agent Authorization Profile) 5个JWT声明.

    完美映射RuleLayer的5个Bidder：
    - agent → PermissionBidder
    - capabilities → SafetyVetoBidder
    - task → IntentConsistencyBidder
    - delegation → AntiCollusionBidder
    - oversight → ComplianceBidder
    """
    agent: str = ""           # Agent身份标识
    capabilities: list = field(default_factory=list)  # 能力声明
    task: str = ""            # 任务描述
    delegation: list = field(default_factory=list)     # 委派链
    oversight: str = ""       # 监督策略

    def to_dict(self) -> dict:
        return {
            "agent": self.agent,
            "capabilities": self.capabilities,
            "task": self.task,
            "delegation": self.delegation,
            "oversight": self.oversight,
        }

    def to_jwt_payload(self) -> dict:
        """转换为JWT payload格式."""
        return {
            "iss": self.agent,
            "cap": self.capabilities,
            "task": self.task,
            "del": self.delegation,
            "ovs": self.oversight,
            "iat": int(time.time()),
        }


@dataclass
class A2ATask:
    """A2A任务 — 对齐A2A v1.0规范."""
    task_id: str
    agent_id: str
    state: A2ATaskState = A2ATaskState.SUBMITTED
    description: str = ""
    input_data: Any = None
    output_data: Any = None
    error: str = ""
    aap_claims: Optional[AAPClaims] = None
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    # §2-3 延伸项：流式工件（中间产物）。任务执行过程中的代码/文档/数据按
    # A2A artifacts 格式登记，供 SSE 流回传。
    artifacts: list = field(default_factory=list)

    def add_artifact(
        self,
        artifact_id: str,
        name: str,
        content: str,
        mime_type: str = "text/plain",
        index: int = 0,
    ) -> None:
        """把一个中间产物按 A2A artifacts 格式登记到任务。"""
        self.artifacts.append({
            "artifactId": artifact_id,
            "name": name,
            "index": index,
            "parts": [{"kind": "text", "text": content}],
            "mimeType": mime_type,
        })

    def to_artifacts_payload(self) -> dict:
        """导出符合 A2A ``tasks/artifacts`` 约定的 payload（供 SSE 回传）。"""
        return {"taskId": self.task_id, "artifacts": self.artifacts}

    def to_event(self, event_type: str) -> dict:
        """导出符合 A2A task 事件约定的 SSE 事件包。"""
        payload: dict = {
            "taskId": self.task_id,
            "state": self.state.value,
            "eventType": event_type,
            "timestamp": time.time(),
        }
        if event_type == "artifact":
            payload["artifacts"] = self.artifacts
        return payload

    def transition(self, new_state: A2ATaskState) -> None:
        """状态转换 — 验证合法性."""
        valid_transitions = {
            A2ATaskState.SUBMITTED: [A2ATaskState.WORKING, A2ATaskState.REJECTED, A2ATaskState.CANCELED],
            A2ATaskState.WORKING: [A2ATaskState.COMPLETED, A2ATaskState.FAILED, A2ATaskState.INPUT_REQUIRED, A2ATaskState.CANCELED],
            A2ATaskState.INPUT_REQUIRED: [A2ATaskState.WORKING, A2ATaskState.CANCELED],
            A2ATaskState.COMPLETED: [],  # 终态
            A2ATaskState.FAILED: [],     # 终态
            A2ATaskState.CANCELED: [],   # 终态
            A2ATaskState.REJECTED: [],   # 终态
        }

        if new_state not in valid_transitions.get(self.state, []):
            logger.warning(
                "A2ATask: invalid transition %s → %s for task [%s]",
                self.state.value, new_state.value, self.task_id,
            )
            return

        self.state = new_state
        self.updated_at = time.time()

    def to_agent_uri(self, host: str = "localhost") -> str:
        """生成agent:// URI — IETF草案标准化寻址."""
        params = {"task": self.task_id} if self.task_id else {}
        query = urlencode(params) if params else ""
        uri = f"agent://{host}/{self.agent_id}"
        if query:
            uri += f"?{query}"
        return uri


class A2ARouter:
    """A2A路由器 — Agent Gateway ID解析 + agent:// URI.

    职责：
    1. 解析agent:// URI到具体Agent
    2. 管理Agent Card（签名身份描述）
    3. 路由任务到合适的Agent
    """

    def __init__(self):
        self._agent_cards: dict[str, dict] = {}  # agent_id → Agent Card
        self._tasks: dict[str, A2ATask] = {}

    def register_agent(self, agent_id: str, card: dict) -> None:
        """注册Agent Card."""
        self._agent_cards[agent_id] = card

    def resolve_uri(self, uri: str) -> Optional[dict]:
        """解析agent:// URI到Agent Card."""
        if not uri.startswith("agent://"):
            return None

        # 简化解析：agent://{host}/{agent_id}?task={task_id}
        path = uri[8:]  # 去掉 "agent://"
        parts = path.split("/")
        if len(parts) < 2:
            return None

        agent_id = parts[1].split("?")[0]
        return self._agent_cards.get(agent_id)

    def create_task(
        self,
        agent_id: str,
        description: str,
        aap_claims: Optional[AAPClaims] = None,
    ) -> A2ATask:
        """创建A2A任务."""
        import uuid
        task_id = str(uuid.uuid4())[:8]
        task = A2ATask(
            task_id=task_id,
            agent_id=agent_id,
            description=description,
            aap_claims=aap_claims,
        )
        self._tasks[task_id] = task
        return task

    def get_task(self, task_id: str) -> Optional[A2ATask]:
        """获取任务."""
        return self._tasks.get(task_id)

    def get_stats(self) -> dict:
        """获取路由统计."""
        state_counts = {}
        for task in self._tasks.values():
            state_counts[task.state.value] = state_counts.get(task.state.value, 0) + 1
        return {
            "registered_agents": len(self._agent_cards),
            "total_tasks": len(self._tasks),
            "task_states": state_counts,
        }
