# -*- coding: utf-8 -*-
"""Recipe 配方 HTTP 路由（P3 前端对接层）。"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/recipes", tags=["recipes"])


def _recipe_runner():
    try:
        from ...agents.skills import recipe_runner

        return recipe_runner
    except Exception:  # pragma: no cover
        return None


class RecipeRunRequest(BaseModel):
    inputs: dict = Field(default_factory=dict)
    run_id: str | None = None


class RecipeScheduleRequest(BaseModel):
    cron: str = Field(..., description="5-field cron expression")
    inputs: dict = Field(default_factory=dict)
    enabled: bool = True
    channel: Optional[str] = None
    user_id: str = "default"
    session_id: Optional[str] = None


def build_recipe_cron_spec(
    name: str,
    display_name: str,
    goal: str,
    *,
    cron: str,
    inputs: dict,
    enabled: bool = True,
    channel: Optional[str] = None,
    user_id: str = "default",
    session_id: Optional[str] = None,
) -> dict:
    """构造 CronJobSpec 兼容 dict（task_type=text，纯标准库可测）。"""
    return {
        "name": f"[recipe] {display_name or name}",
        "enabled": enabled,
        "schedule": {"type": "cron", "cron": cron},
        "task_type": "text",
        "text": goal,
        "dispatch": {
            "type": "channel",
            **({"channel": channel} if channel else {}),
            "target": {
                "user_id": user_id,
                "session_id": session_id or f"recipe-{name}",
            },
        },
        "meta": {
            "kind": "yanzhiti.recipe",
            "recipe": name,
            "inputs": inputs,
        },
    }


@router.get("")
async def list_recipes_endpoint() -> dict:
    rr = _recipe_runner()
    if rr is None:
        return {"recipes": []}
    return {"recipes": rr.list_recipes()}


@router.get("/{name}")
async def get_recipe_endpoint(name: str) -> dict:
    rr = _recipe_runner()
    if rr is None:
        raise HTTPException(status_code=501, detail="recipe runner unavailable")
    try:
        spec = rr.get_recipe(name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return yaml_safe(spec)


def yaml_safe(spec: dict) -> dict:  # noqa: D103 - trivial passthrough
    return spec


@router.post("/{name}/run")
async def run_recipe_endpoint(name: str, body: RecipeRunRequest) -> dict:
    rr = _recipe_runner()
    if rr is None:
        raise HTTPException(status_code=501, detail="recipe runner unavailable")
    try:
        return await rr.run_recipe(name, body.inputs, run_id=body.run_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{name}/start")
async def start_recipe_endpoint(name: str, body: RecipeRunRequest) -> dict:
    """后台启动 pipeline 引擎配方，立即返回 run_id（进度走 SSE）。"""
    rr = _recipe_runner()
    if rr is None:
        raise HTTPException(status_code=501, detail="recipe runner unavailable")
    try:
        return await rr.start_recipe_background(
            name, body.inputs, run_id=body.run_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/{name}/schedule")
async def schedule_recipe_endpoint(
    name: str,
    body: RecipeScheduleRequest,
    request: Request,
) -> dict:
    """把配方实例化为一条真实定时任务（复用既有 CronManager）。"""
    rr = _recipe_runner()
    if rr is None:
        raise HTTPException(status_code=501, detail="recipe runner unavailable")
    try:
        spec = rr.get_recipe(name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        goal = rr.render_goal(spec, body.inputs)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    payload = build_recipe_cron_spec(
        name,
        str(spec.get("display_name") or name),
        goal,
        cron=body.cron.strip(),
        inputs=rr.render_inputs(spec, body.inputs),
        enabled=body.enabled,
        channel=body.channel,
        user_id=body.user_id,
        session_id=body.session_id,
    )

    try:
        from pydantic import ValidationError

        from ..crons.api import get_cron_manager
        from ..crons.models import CronJobSpec

        job_spec = CronJobSpec.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    mgr = await get_cron_manager(request)
    import uuid as _uuid

    created = job_spec.model_copy(update={"id": str(_uuid.uuid4())})
    try:
        await mgr.create_or_replace_job(created)
    except Exception as exc:  # manager 层参数校验失败 → 422
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "job_id": created.id,
        "name": created.name,
        "cron": body.cron,
        "enabled": created.enabled,
    }


@router.post("/{name}/cron-payload")
async def recipe_cron_payload_endpoint(
    name: str,
    body: RecipeRunRequest,
) -> dict[str, Any]:
    rr = _recipe_runner()
    if rr is None:
        raise HTTPException(status_code=501, detail="recipe runner unavailable")
    try:
        return rr.to_cron_payload(name, body.inputs)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
