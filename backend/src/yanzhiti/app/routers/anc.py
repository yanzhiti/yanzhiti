# -*- coding: utf-8 -*-
"""ANC（Agent 原生云）API。

给前端与 CLI 提供：连通性自检、组织接入、手动同步、隐私预览、
合并建议裁决、组织进化仪表盘。

所有端点都遵循同一条原则：**云端不可用时返回结构化的失败信息，
而不是抛 5xx**。ANC 是增强能力，它的故障不该表现为主应用的故障。
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...anc.client import get_anc_client, reset_anc_client
from ...anc.config import ANCConfig, get_anc_config, set_anc_config
from ...anc.privacy import describe_tier
from ...anc.scheduler import get_scheduler

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/anc", tags=["anc"])


class ANCSettingsRequest(BaseModel):
    """ANC 接入设置。字段留空表示不修改。"""

    enabled: Optional[bool] = Field(None, description="总开关")
    base_url: Optional[str] = Field(None, description="ANC 服务端地址")
    org_id: Optional[str] = Field(None, description="组织 ID")
    join_secret: Optional[str] = Field(None, description="入伙凭据")
    node_label: Optional[str] = Field(None, description="本节点显示名")
    human_name: Optional[str] = Field(None, description="使用者姓名")
    privacy_tier: Optional[str] = Field(
        None, description="isolated / semantic / full"
    )
    auto_sync: Optional[bool] = Field(None, description="后台周期同步")
    sync_interval_seconds: Optional[float] = Field(
        None, gt=0, description="同步周期（秒）"
    )


class AdoptionRequest(BaseModel):
    merge_id: str
    adopted: bool
    note: str = ""
    observed_reward: float = 0.0


@router.get("/status")
def get_status() -> dict[str, Any]:
    """ANC 完整状态：本地配置 + 云端连通性 + 调度器。

    前端设置页用这一个接口就能画出全部状态。
    """
    client = get_anc_client()
    return {
        **client.status(),
        "scheduler": get_scheduler().status(),
        "privacy_options": {
            tier: describe_tier(tier)
            for tier in ("isolated", "semantic", "full")
        },
    }


@router.get("/health")
def get_health() -> dict[str, Any]:
    """只探测云端可达性。用于"测试连接"按钮。"""
    return get_anc_client().health()


@router.put("/settings")
def update_settings(req: ANCSettingsRequest) -> dict[str, Any]:
    """更新接入设置并热生效。

    改动会立刻重建客户端与调度器——不需要重启应用。
    """
    current = get_anc_config()
    data = current.model_dump()
    for key, value in req.model_dump(exclude_none=True).items():
        data[key] = value

    tier = data.get("privacy_tier")
    if tier not in {"isolated", "semantic", "full"}:
        raise HTTPException(status_code=400, detail=f"invalid privacy_tier: {tier}")

    try:
        set_anc_config(ANCConfig(**data))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 重建客户端与调度器，让新配置立刻生效
    scheduler = get_scheduler()
    scheduler.stop()
    reset_anc_client()
    from ...anc import scheduler as scheduler_module

    scheduler_module._scheduler = None  # noqa: SLF001 - 单例重置
    get_scheduler().start()

    return {"ok": True, "status": get_anc_client().status()}


@router.post("/register")
def register(force: bool = False) -> dict[str, Any]:
    """入伙组织并领取令牌。"""
    return get_anc_client().register(force=force)


@router.get("/preview")
def preview_upload() -> dict[str, Any]:
    """上行预览：本次会把什么发出去。

    员工能亲眼看到发出去的内容，是这个功能能被接受的前提。
    """
    return get_anc_client().preview()


@router.post("/sync")
def sync_now() -> dict[str, Any]:
    """立即执行一次完整同步。"""
    return get_scheduler().trigger()


@router.post("/push")
def push_now() -> dict[str, Any]:
    """只上行。"""
    client = get_anc_client()
    return client.push(client.collect())


@router.post("/pull")
def pull_now(limit: int = 0) -> dict[str, Any]:
    """只下行。返回值裁掉完整 op 列表，只给计数。"""
    result = get_anc_client().pull(limit=limit)
    ops = result.pop("ops", [])
    result["ops_count"] = len(ops)
    result["ops_preview"] = ops[:10]
    return result


@router.get("/patches")
def get_patches(run_merge: bool = False) -> dict[str, Any]:
    """取云端为本节点定制的合并建议。"""
    return get_anc_client().fetch_patches(run_merge=run_merge)


@router.post("/patches/adopt")
def adopt_patch(req: AdoptionRequest) -> dict[str, Any]:
    """人工裁决一条合并建议。"""
    return get_anc_client().adopt(
        req.merge_id,
        req.adopted,
        note=req.note,
        observed_reward=req.observed_reward,
    )


@router.get("/conflicts")
def get_conflicts() -> dict[str, Any]:
    """组织内的知识分歧。

    冲突是**保留**的：这里展示的每一组都代表"团队内对这件事有不同做法"，
    需要人来定夺，而不是让最后写入的人悄悄覆盖别人。
    """
    return get_anc_client().conflicts()


@router.get("/dashboard")
def get_dashboard() -> dict[str, Any]:
    """组织进化仪表盘：谁在贡献、谁在受益、采纳率如何。"""
    return get_anc_client().dashboard()


@router.post("/scheduler/start")
def start_scheduler() -> dict[str, Any]:
    started = get_scheduler().start()
    return {"ok": started, **get_scheduler().status()}


@router.post("/scheduler/stop")
def stop_scheduler() -> dict[str, Any]:
    get_scheduler().stop()
    return {"ok": True, **get_scheduler().status()}
