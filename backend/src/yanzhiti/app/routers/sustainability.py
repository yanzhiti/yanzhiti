# -*- coding: utf-8 -*-
"""Sustainability API — 暴露"绿色维度"聚合度量给前端用量面板.

对应《数智觉醒》"效率-智能-可持续协同演进"中的可持续可观测。度量来自
:mod:`yanzhiti.governance.sustainability` 的进程内环形缓冲（每次 agent
运行由 AgentExecutor 写入）。
"""

from __future__ import annotations

from fastapi import APIRouter

from ...governance.sustainability import aggregate

router = APIRouter(prefix="/sustainability", tags=["sustainability"])


@router.get(
    "",
    summary="Get sustainability summary",
    description="Return aggregated energy/carbon metrics for the current process",
)
async def get_sustainability() -> dict:
    """返回本进程累计的能耗与碳排估算（绿色指标）。"""
    return aggregate()
