# -*- coding: utf-8 -*-
"""认知架构运行时状态 API（蓝图可视化后端）。

GET /agent-cognitive-state  返回认知架构运行时聚合状态（G/H/P1-D/耦合/反思），
供前端「认知偏好可视化」面板读取。数据源自持久化存储（见 agents.cognitive_state），
不依赖活动 agent 实例，安全可轮询。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from ...agents.cognitive_state import build_cognitive_state

router = APIRouter(prefix="/agent-cognitive-state", tags=["cognitive-state"])


@router.get("")
async def get_cognitive_state(
    user_id: str = Query("default", description="用户 id（长期模型意图分布归属）"),
):
    """返回认知架构运行时状态快照。"""
    return build_cognitive_state(user_id=user_id)
