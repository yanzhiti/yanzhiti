# -*- coding: utf-8 -*-
"""API router for IM ↔ Web account identity mapping management.

镜像 access_control 路由的组织方式：按请求所属 agent workspace 取
store（多 agent 隔离），提供绑定 / 解绑 / 查询 / 未绑定候选发现。

深链配合：绑定后 IM 消息的 trace 与 request.metadata 会带出
``web_account``，回复末尾附带的网页直达链接为 ``/chat/{chat_id}``。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..channels.entry_governance import get_identity_mapper

router = APIRouter(prefix="/identity-map", tags=["identity-map"])


async def _get_mapper(request: Request):
    """Get the IdentityMapper for the current agent workspace."""
    from ..agent_context import get_agent_for_request

    workspace = await get_agent_for_request(request)
    workspace_dir = Path(workspace.workspace_dir)
    return get_identity_mapper(workspace_dir)


# ── Request / Response schemas ──────────────────────────────────────────────


class IdentityMapEntry(BaseModel):
    channel: str
    im_user_id: str
    web_account: str = ""


class BindBody(BaseModel):
    """Unified body for single or batch bind operations."""

    entries: List[IdentityMapEntry] = Field(min_length=1)


class UnbindBody(BaseModel):
    """Unified body for single or batch unbind operations."""

    entries: List[IdentityMapEntry] = Field(min_length=1)


class MappingItem(BaseModel):
    channel: str
    im_user_id: str
    web_account: str
    updated_at: float = 0.0


class IdentityMapResponse(BaseModel):
    mappings: List[MappingItem] = Field(default_factory=list)
    total: int = 0
    by_channel: Dict[str, int] = Field(default_factory=dict)


class UnboundItem(BaseModel):
    channel: str
    im_user_id: str
    last_chat_name: str = ""
    chat_count: int = 0


class UnboundResponse(BaseModel):
    unbound: List[UnboundItem] = Field(default_factory=list)
    total: int = 0


# ── Endpoints ───────────────────────────────────────────────────────────────


@router.get("", response_model=IdentityMapResponse)
async def list_mappings(request: Request) -> IdentityMapResponse:
    """全量映射列表 + 按 channel 统计。"""
    mapper = await _get_mapper(request)
    with mapper._lock:  # pylint: disable=protected-access
        raw = dict(mapper._load())  # pylint: disable=protected-access
    mappings: List[MappingItem] = []
    by_channel: Dict[str, int] = {}
    for key, entry in sorted(raw.items()):
        item = MappingItem(
            channel=str(entry.get("channel", "")),
            im_user_id=str(entry.get("im_user_id", "")),
            web_account=str(entry.get("web_account", "")),
            updated_at=float(entry.get("updated_at", 0.0)),
        )
        mappings.append(item)
        by_channel[item.channel] = by_channel.get(item.channel, 0) + 1
    return IdentityMapResponse(
        mappings=mappings,
        total=len(mappings),
        by_channel=by_channel,
    )


@router.get("/lookup")
async def lookup_mapping(
    request: Request,
    channel: str,
    user_id: str,
) -> Dict[str, Any]:
    """查单条映射；未绑定时 bound=false。"""
    mapper = await _get_mapper(request)
    account = mapper.resolve(channel, user_id)
    return {
        "channel": channel,
        "im_user_id": user_id,
        "bound": bool(account),
        "web_account": account,
    }


@router.get("/accounts/{account_id}")
async def list_account_users(
    request: Request,
    account_id: str,
) -> Dict[str, Any]:
    """反查某 Web 账号名下的全部 IM 身份。"""
    mapper = await _get_mapper(request)
    return {
        "web_account": account_id,
        "identities": mapper.users_of(account_id),
    }


@router.post("/bind")
async def bind_identities(request: Request, body: BindBody) -> Dict[str, Any]:
    """绑定（批量）。web_account 为空视为解绑该条。"""
    mapper = await _get_mapper(request)
    bound = 0
    for entry in body.entries:
        if not entry.channel or not entry.im_user_id:
            raise HTTPException(
                status_code=400,
                detail="channel and im_user_id are required",
            )
        mapper.map_user(entry.channel, entry.im_user_id, entry.web_account)
        if entry.web_account:
            bound += 1
    return {"bound": bound, "unbound": len(body.entries) - bound}


@router.post("/unbind")
async def unbind_identities(
    request: Request,
    body: UnbindBody,
) -> Dict[str, Any]:
    """解绑（批量）。

    幂等：解绑不存在的映射不计入 removed，整体仍返回 200。
    返回 ``removed`` 列表记录每条解绑前的账号，供审计 / 误操作恢复
    （恢复即对相同 entries 重新调用 ``/bind``）。
    """
    mapper = await _get_mapper(request)
    removed: List[Dict[str, str]] = []
    for entry in body.entries:
        if not entry.channel or not entry.im_user_id:
            raise HTTPException(
                status_code=400,
                detail="channel and im_user_id are required",
            )
        previous = mapper.remove_user(entry.channel, entry.im_user_id)
        if previous:
            removed.append(
                {
                    "channel": entry.channel,
                    "im_user_id": entry.im_user_id,
                    "web_account": previous,
                },
            )
    return {
        "requested": len(body.entries),
        "unbound": len(removed),
        "removed": removed,
    }


@router.delete("/accounts/{account_id}")
async def unbind_account(
    request: Request,
    account_id: str,
) -> Dict[str, Any]:
    """按账号一键解绑：移除该 Web 账号名下的全部 IM 身份绑定。

    用于账号注销 / 清理场景。返回被移除的身份列表（含原账号），
    可整批回传 ``/bind`` 恢复。
    """
    mapper = await _get_mapper(request)
    removed = mapper.remove_account(account_id)
    return {
        "web_account": account_id,
        "unbound": len(removed),
        "removed": removed,
    }


@router.get("/unbound", response_model=UnboundResponse)
async def list_unbound_users(
    request: Request,
    channel: Optional[str] = None,
) -> UnboundResponse:
    """列出"有会话但尚未绑定"的 IM 身份，供绑定界面做候选。

    数据来源为当前 workspace 的 chats 列表（channel != console），
    可用 ``channel`` 参数缩小范围。
    """
    from ..agent_context import get_agent_for_request

    workspace = await get_agent_for_request(request)
    mapper = await _get_mapper(request)

    chats = await workspace.chat_manager.list_chats()
    agg: Dict[tuple, UnboundItem] = {}
    for chat in chats:
        ch = str(getattr(chat, "channel", "") or "")
        uid = str(getattr(chat, "user_id", "") or "")
        if not ch or not uid or ch == "console":
            continue
        if channel and ch != channel:
            continue
        key = (ch, uid)
        item = agg.setdefault(
            key,
            UnboundItem(channel=ch, im_user_id=uid),
        )
        item.chat_count += 1
        name = str(getattr(chat, "name", "") or "")
        if name and not item.last_chat_name:
            item.last_chat_name = name

    unbound: List[UnboundItem] = []
    for (ch, uid), item in agg.items():
        if not mapper.resolve(ch, uid):
            unbound.append(item)
    unbound.sort(key=lambda i: (i.channel, i.im_user_id))
    return UnboundResponse(unbound=unbound, total=len(unbound))
