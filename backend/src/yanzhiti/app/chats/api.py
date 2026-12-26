# -*- coding: utf-8 -*-
"""Chat management API."""
from __future__ import annotations
import asyncio
import json
import logging
from pathlib import Path
from typing import Optional
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from yanzhiticore.message import Msg
from yanzhiticore.state import AgentState

from .session import SafeJSONSession
from .manager import ChatManager
from .models import (
    ChatSpec,
    ChatUpdate,
    ChatHistory,
)
from .utils import agentscope_msg_to_message, parse_legacy_memory_state

logger = logging.getLogger(__name__)

# 进程内客户 Agent 缓存：user_id -> CustomerAgent（惰性创建，生命周期跨会话）。
# 对应 AI-Native 组织原则 #1：单客户专属 Agent，跨会话保留长期记忆与画像。
_CUSTOMER_AGENTS: dict[str, "CustomerAgent"] = {}
_CUSTOMER_AGENTS_LOCK = None  # 惰性创建于首次访问（避免导入期事件循环依赖）


def _get_customer_agent_lock() -> "asyncio.Lock":
    global _CUSTOMER_AGENTS_LOCK
    if _CUSTOMER_AGENTS_LOCK is None:
        _CUSTOMER_AGENTS_LOCK = asyncio.Lock()
    return _CUSTOMER_AGENTS_LOCK


def _build_customer_agent(user_id: str, working_dir: str) -> "CustomerAgent":
    """构造 CustomerAgent：优先注入 XINGZIERAI 实例化后端，缺包则默认 Noop。"""
    from ...agents.customer_agent import (
        CustomerAgent,
        CustomerAgentConfig,
        XingzieraiInstanceAdapter,
    )
    backend = None
    try:
        backend = XingzieraiInstanceAdapter()
    except Exception:
        backend = None  # NoopInstanceBackend 默认
    return CustomerAgent(
        CustomerAgentConfig(
            customer_id=user_id,
            working_dir=working_dir,
            instance_backend=backend,
        )
    )


async def get_customer_agent_for_user(user_id: str, working_dir: str) -> "CustomerAgent":
    """惰性取/建客户级 Agent（进程内缓存，跨 chat 会话复用）。"""
    if not user_id:
        user_id = "anonymous"
    async with _get_customer_agent_lock():
        ca = _CUSTOMER_AGENTS.get(user_id)
        if ca is None:
            ca = _build_customer_agent(user_id, working_dir)
            _CUSTOMER_AGENTS[user_id] = ca
            # 启动（provision 运行单元 / 初始化记忆与基因），异常静默降级。
            try:
                await ca.start()
            except Exception as exc:
                logger.warning("[chats] CustomerAgent.start 失败(忽略): %s", exc)
        return ca


router = APIRouter(prefix="/chats", tags=["chats"])


async def get_workspace(request: Request):
    """Get the workspace for the active agent."""
    from ..agent_context import get_agent_for_request

    return await get_agent_for_request(request)


async def get_chat_manager(
    request: Request,
) -> ChatManager:
    """Get the chat manager for the active agent.

    Args:
        request: FastAPI request object

    Returns:
        ChatManager instance for the specified agent

    Raises:
        HTTPException: If manager is not initialized
    """
    workspace = await get_workspace(request)
    return workspace.chat_manager


async def get_session(
    request: Request,
) -> SafeJSONSession:
    """Get the session for the active agent.

    副作用：自动为当前用户绑定（或复用）客户级 Agent（原则 #1），挂到
    ``session.customer_agent``，供消息处理调用 ``recall()`` / ``fire_law()``。

    Args:
        request: FastAPI request object

    Returns:
        SafeJSONSession instance for the specified agent

    Raises:
        HTTPException: If session is not initialized
    """
    workspace = await get_workspace(request)
    session = workspace.session
    # 端到端打通：把客户级 Agent 绑定到本次会话。
    if not getattr(session, "customer_agent", None):
        # user_id 优先取 query（前端可传 ?user_id=），回退 workspace 的 user_id。
        user_id = request.query_params.get("user_id") or getattr(
            workspace, "user_id", None
        ) or workspace.agent_id
        try:
            ca = await get_customer_agent_for_user(user_id, str(workspace.workspace_dir))
            session.customer_agent = ca
        except Exception as exc:  # 静默降级：绑定失败不影响普通会话
            logger.warning("[chats] 绑定 CustomerAgent 失败(忽略): %s", exc)
            session.customer_agent = None
    return session


def notify_tool_outcome(session: SafeJSONSession, tool: str, ok: bool) -> None:
    """工具成功/失败时触发客户基因业务定律 + 结果落盘（原则 #1/#4）。

    由 ``CustomerContextMiddleware.on_acting`` 统一调用（挂钩工具执行出口），
    无需在 agent runner 处再显式注入（原则 #5 精简工作流：单一接入口，零重复）。
    内部委托 ``session.customer_agent.notify``（统一入口：fire_law 触发基因定律 +
    追加 notifications.jsonl 结构化结果），无客户 Agent 时静默 no-op。
    """
    ca = getattr(session, "customer_agent", None)
    if ca is not None:
        try:
            ca.notify(tool, ok)
        except Exception as exc:  # 静默
            logger.debug("[chats] notify_tool_outcome 失败(忽略): %s", exc)


async def build_customer_context(session: SafeJSONSession, query: str, top_k: int = 5) -> str:
    """把客户跨会话记忆检索结果注入系统提示（原则 #1 主动服务能力）。

    返回拼接好的上下文文本；无客户 Agent / 无记忆时返回空串。
    由 ``CustomerContextMiddleware.on_system_prompt`` 统一调用（组装 system prompt 处），
    无需在 agent runner 处再显式注入（原则 #5 精简工作流：单一接入口，零重复）。
    """
    ca = getattr(session, "customer_agent", None)
    if ca is None:
        return ""
    try:
        hits = await ca.recall(query, top_k=top_k)
    except Exception:
        return ""
    if not hits:
        return ""
    lines = []
    for h in hits:
        text = h.get("text") or h.get("content") or ""
        if text:
            lines.append(f"- {text}")
    return "\n".join(lines)


def aggregate_org_intelligence(root: Path) -> dict:
    """只读聚合工作区内所有 ``notifications.jsonl``（客户 Agent 结果反馈落盘）。

    :param root: 工作区根目录（递归扫描其下所有 ``notifications.jsonl``）。
    :returns: 聚合结构（total/ok/success_rate/bound_customers/by_tool/recent）。
        无数据时返回全零结构。纯只读，不影响任何推理链路。
    """
    notif_files = list(root.rglob("notifications.jsonl"))
    total = 0
    ok = 0
    by_tool: dict[str, dict[str, int]] = {}
    customers: set[str] = set()
    recent: list[dict] = []
    for f in notif_files:
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                total += 1
                is_ok = bool(rec.get("ok"))
                ok += 1 if is_ok else 0
                tool = rec.get("tool") or "unknown"
                bd = by_tool.setdefault(tool, {"ok": 0, "total": 0})
                bd["total"] += 1
                if is_ok:
                    bd["ok"] += 1
                cid = rec.get("customer_id")
                if cid:
                    customers.add(cid)
                ts = rec.get("ts")
                if ts is not None:
                    recent.append(
                        {"ts": ts, "tool": tool, "ok": is_ok, "customer_id": cid}
                    )
        except Exception as exc:  # 单文件读失败不影响整体
            logger.debug("[org-intelligence] 读 %s 失败(忽略): %s", f, exc)
    recent.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    return {
        "total": total,
        "ok": ok,
        "success_rate": (ok / total) if total else None,
        "bound_customers": len(customers),
        "by_tool": by_tool,
        "recent": recent[:50],
    }


@router.get("/org-intelligence/summary")
async def org_intelligence_summary(
    workspace=Depends(get_workspace),
):
    """只读聚合组织智能信号（原则 #1/#4 的运行视图）。

    扫描工作区内所有 ``notifications.jsonl``（客户 Agent 结果反馈落盘），
    聚合：总通知数、成功数、成功率、绑定客户数、按工具分布、最近活动。
    零开销、纯只读，不影响任何推理链路；无数据时返回全零结构。
    """
    return aggregate_org_intelligence(Path(str(workspace.workspace_dir)))


@router.get("", response_model=list[ChatSpec])
async def list_chats(
    user_id: Optional[str] = Query(None, description="Filter by user ID"),
    channel: Optional[str] = Query(None, description="Filter by channel"),
    mgr: ChatManager = Depends(get_chat_manager),
    workspace=Depends(get_workspace),
):
    """List all chats with optional filters.

    Args:
        user_id: Optional user ID to filter chats
        channel: Optional channel name to filter chats
        mgr: Chat manager dependency
    """
    chats = await mgr.list_chats(user_id=user_id, channel=channel)
    tracker = workspace.task_tracker
    result = []
    for spec in chats:
        status = await tracker.get_status(spec.id)
        result.append(spec.model_copy(update={"status": status}))
    return result


@router.post("", response_model=ChatSpec)
async def create_chat(
    request: ChatSpec,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Create a new chat.

    Server generates chat_id (UUID) automatically.

    Args:
        request: Chat creation request
        mgr: Chat manager dependency

    Returns:
        Created chat spec with UUID
    """
    chat_id = str(uuid4())
    spec = ChatSpec(
        id=chat_id,
        name=request.name,
        session_id=request.session_id,
        user_id=request.user_id,
        channel=request.channel,
        meta=request.meta,
    )
    return await mgr.create_chat(spec)


@router.post("/batch-delete", response_model=dict)
async def batch_delete_chats(
    chat_ids: list[str],
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Delete chats by chat IDs.

    Args:
        chat_ids: List of chat IDs
        mgr: Chat manager dependency
    Returns:
        True if deleted, False if failed

    """
    deleted = await mgr.delete_chats(chat_ids=chat_ids)
    return {"deleted": deleted}


@router.get("/{chat_id}", response_model=ChatHistory)
async def get_chat(
    chat_id: str,
    mgr: ChatManager = Depends(get_chat_manager),
    session: SafeJSONSession = Depends(get_session),
    workspace=Depends(get_workspace),
):
    """Get detailed information about a specific chat by UUID.

    Args:
        request: FastAPI request (for agent context)
        chat_id: Chat UUID
        mgr: Chat manager dependency
        session: SafeJSONSession dependency

    Returns:
        ChatHistory with messages and status (idle/running)

    Raises:
        HTTPException: If chat not found (404)
    """
    chat_spec = await mgr.get_chat(chat_id)
    if not chat_spec:
        # Fallback: clients (e.g. the chat UI after a reload) may address a
        # conversation by its session_id (the local id) rather than the backend
        # UUID. Resolve it so Auto Mode / console conversations survive reloads.
        resolved_id = await mgr.get_chat_id_by_session(chat_id, channel=None)
        if resolved_id:
            chat_spec = await mgr.get_chat(resolved_id)
    if not chat_spec:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )

    state = await session.get_session_state_dict(
        chat_spec.session_id,
        chat_spec.user_id,
        chat_spec.channel,
    )
    status = await workspace.task_tracker.get_status(chat_id)
    if not state:
        return ChatHistory(messages=[], status=status)

    agent_raw = state.get("agent", {})
    memories: list[Msg] = []

    state_raw = agent_raw.get("state")
    if isinstance(state_raw, dict):
        try:
            agent_state = AgentState.model_validate(state_raw)
            memories = list(agent_state.context)
        except Exception:
            logger.debug(
                "Failed to parse agent.state, falling back to legacy",
                exc_info=True,
            )

    # Legacy fallback: 1.x ``agent.memory`` format.
    if not memories:
        memory_raw = agent_raw.get("memory", {})
        if memory_raw:
            memories, _summary = parse_legacy_memory_state(memory_raw)

    messages = agentscope_msg_to_message(memories)
    return ChatHistory(messages=messages, status=status)


@router.put("/{chat_id}", response_model=ChatSpec)
async def update_chat(
    chat_id: str,
    spec: ChatUpdate,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Update an existing chat.

    Args:
        chat_id: Chat UUID
        spec: Partial chat update payload
        mgr: Chat manager dependency

    Returns:
        Updated chat spec

    Raises:
        HTTPException: If chat not found (404)
    """
    updated = await mgr.patch_chat(chat_id, spec)
    if updated is None:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )
    return updated


@router.delete("/{chat_id}", response_model=dict)
async def delete_chat(
    chat_id: str,
    mgr: ChatManager = Depends(get_chat_manager),
):
    """Delete a chat by UUID.

    Note: This only deletes the chat spec (UUID mapping).
    JSONSession state is NOT deleted.

    Args:
        chat_id: Chat UUID
        mgr: Chat manager dependency

    Returns:
        True if deleted, False if failed

    Raises:
        HTTPException: If chat not found (404)
    """
    deleted = await mgr.delete_chats(chat_ids=[chat_id])
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail=f"Chat not found: {chat_id}",
        )
    return {"deleted": True}
