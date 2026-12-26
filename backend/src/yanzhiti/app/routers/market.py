# -*- coding: utf-8 -*-
"""Skill Market HTTP routes.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...market import (
    MarketResult,
    MarketSearchError,
    ProviderInfo,
    list_categories,
    list_providers,
    search_market,
)
from ...market.providers import PROVIDERS


router = APIRouter(prefix="/market", tags=["market"])


# ---------------------------------------------------------------------------
# Optional integrations (lazy imports so a missing module never breaks the
# whole market router — 护城河补强之二/三 接入点).
# ---------------------------------------------------------------------------
def _get_sop_runner():
    try:
        from ...agents.skills.sop_runner import list_sops, run_sop
        return list_sops, run_sop
    except Exception:
        return None, None


def _get_metering():
    try:
        from ...market.metering import get_metrics, record_usage
        return get_metrics, record_usage
    except Exception:
        return None, None


# ---------------------------------------------------------------------------
# pm-skills 移植：技能流水线（调研→竞品→PRD→评审→埋点）
# ---------------------------------------------------------------------------
class PipelineRunRequest(BaseModel):
    pipeline_slug: str
    inputs: dict = Field(default_factory=dict)
    run_id: str | None = None
    caller_user: str = "anonymous"


@router.post("/pipeline/start")
async def start_pipeline_endpoint(body: PipelineRunRequest) -> dict:
    """后台启动流水线，立即返回 run_id；进度走 SSE 订阅。"""
    try:
        from ...agents.skills.pipeline_runner import (
            start_pipeline_background,
        )
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=501,
            detail="Pipeline runner not available in this build",
        ) from exc

    try:
        return await start_pipeline_background(
            body.pipeline_slug,
            body.inputs,
            run_id=body.run_id,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/pipeline/runs/{run_id}/progress")
async def stream_pipeline_progress_endpoint(run_id: str, after: int = -1):
    """SSE 进度流：按索引推送事件，支持 ``after`` 补发与心跳保活。"""
    import json as _json

    from fastapi.responses import StreamingResponse

    from ...agents.skills.pipeline_runner import (
        get_pipeline_runs_dir,
        get_run_handle,
        iter_pipeline_events,
    )

    if get_run_handle(run_id) is None:
        # 无内存句柄时确认盘上是否有过该运行（否则明确 404）
        if not (get_pipeline_runs_dir() / run_id / "state.json").exists():
            raise HTTPException(
                status_code=404,
                detail=f"Pipeline run not found: {run_id}",
            )

    async def _gen():
        async for kind, idx, payload in iter_pipeline_events(run_id, after=after):
            if kind == "heartbeat":
                yield ": ping\n\n"
                continue
            yield (
                f"id: {idx}\n"
                f"event: {payload.get('event', 'message')}\n"
                f"data: {_json.dumps(payload, ensure_ascii=False)}\n\n"
            )
        yield ": end\n\n"

    return StreamingResponse(
        _gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/pipeline/list")
async def list_pipelines_endpoint() -> dict:
    try:
        from ...agents.skills.pipeline_runner import list_pipelines

        return {"pipelines": list_pipelines()}
    except Exception:
        return {"pipelines": []}


@router.get("/pipeline/runs/{run_id}")
async def get_pipeline_run_endpoint(run_id: str) -> dict:
    from ...agents.skills.pipeline_runner import get_run

    try:
        return get_run(run_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/pipeline/run")
async def run_pipeline_endpoint(body: PipelineRunRequest) -> dict:
    try:
        from ...agents.skills.pipeline_runner import (
            get_pipeline,
            run_pipeline,
        )
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=501,
            detail="Pipeline runner not available in this build",
        ) from exc

    try:
        spec = get_pipeline(body.pipeline_slug)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    result = await run_pipeline(
        body.pipeline_slug,
        body.inputs,
        run_id=body.run_id,
    )
    _, record_usage = _get_metering()
    if record_usage is not None:
        record_usage(
            skill_slug=body.pipeline_slug,
            caller_user=body.caller_user,
            industry=spec.get("industry"),
            mode="pipeline",
            outcome=None,
        )
    return result


class ProviderInfoSpec(BaseModel):
    key: str
    label: str
    available: bool
    reason: str | None = None
    supports_browse: bool = True


class MarketResultSpec(BaseModel):
    source: str
    slug: str
    name: str
    description: str | None = None
    source_url: str
    version: str | None = None
    author: str | None = None
    icon_url: str | None = None
    stats: dict[str, str | int] | None = None
    # Billing model (护城河补强之三): seat | per_call | result_share | None.
    billing_mode: str | None = None


class MarketSearchErrorSpec(BaseModel):
    provider: str
    message: str


class CategorySpec(BaseModel):
    id: str
    label: str


class MarketSearchRequest(BaseModel):
    query: str = Field("", description="User-typed search string")
    provider_pages: dict[str, int] = Field(
        default_factory=dict,
        description="provider key → page number to request from that provider",
    )
    limit: int = Field(10, ge=1, le=50)
    lang: str = Field("en", description="UI language for locale-aware fields")
    category: str | None = Field(
        None,
        description="Logical category id to browse (see /market/categories)",
    )


class ProviderPageInfo(BaseModel):
    has_more: bool = False
    total: int = 0


class MarketSearchResponse(BaseModel):
    results: list[MarketResultSpec]
    errors: list[MarketSearchErrorSpec]
    by_provider: dict[str, ProviderPageInfo] = Field(default_factory=dict)


@router.get("/providers", response_model=list[ProviderInfoSpec])
async def get_market_providers() -> list[ProviderInfoSpec]:
    return [_provider_info_to_spec(p) for p in list_providers()]


@router.get("/categories", response_model=list[CategorySpec])
async def get_market_categories(lang: str = "en") -> list[CategorySpec]:
    return [CategorySpec(**c) for c in list_categories(lang)]


@router.post("/search", response_model=MarketSearchResponse)
async def market_search(body: MarketSearchRequest) -> MarketSearchResponse:
    unknown = [k for k in body.provider_pages if k not in PROVIDERS]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"unknown providers: {sorted(unknown)}",
        )

    results, errors, by_provider = await search_market(
        query=body.query,
        provider_pages=body.provider_pages,
        limit=body.limit,
        lang=body.lang,
    )
    return MarketSearchResponse(
        results=[_result_to_spec(r) for r in results],
        errors=[_error_to_spec(e) for e in errors],
        by_provider={
            key: ProviderPageInfo(has_more=has_more, total=total)
            for key, (has_more, total) in by_provider.items()
        },
    )


def _provider_info_to_spec(info: ProviderInfo) -> ProviderInfoSpec:
    return ProviderInfoSpec(
        key=info.key,
        label=info.label,
        available=info.available,
        reason=info.reason,
        supports_browse=info.supports_browse,
    )


def _result_to_spec(item: MarketResult) -> MarketResultSpec:
    return MarketResultSpec(
        source=item.source,
        slug=item.slug,
        name=item.name,
        description=item.description,
        source_url=item.source_url,
        version=item.version,
        author=item.author,
        icon_url=item.icon_url,
        stats=item.stats,
        billing_mode=item.billing_mode,
    )


def _error_to_spec(item: MarketSearchError) -> MarketSearchErrorSpec:
    return MarketSearchErrorSpec(
        provider=item.provider,
        message=item.message,
    )


# ---------------------------------------------------------------------------
# 护城河补强之三: usage metering (ecosystem entry point)
# ---------------------------------------------------------------------------
@router.get("/metering")
async def get_metering() -> dict:
    get_metrics, _ = _get_metering()
    if get_metrics is None:
        return {
            "total": 0,
            "by_skill": {},
            "by_industry": {},
            "by_mode": {},
            "success_rate": 0.0,
        }
    return get_metrics()


# ---------------------------------------------------------------------------
# 护城河补强之二: industry SOP list + run
# ---------------------------------------------------------------------------
class SopRunRequest(BaseModel):
    sop_slug: str
    inputs: dict = Field(default_factory=dict)
    caller_user: str = "anonymous"
    industry: str | None = None


@router.get("/sop/list")
async def list_sops_endpoint() -> dict:
    list_sops, _ = _get_sop_runner()
    if list_sops is None:
        return {"sops": []}
    return {"sops": list_sops()}


@router.post("/sop/run")
async def run_sop_endpoint(body: SopRunRequest) -> dict:
    list_sops, run_sop = _get_sop_runner()
    if run_sop is None:
        raise HTTPException(
            status_code=501,
            detail="SOP runner not available in this build",
        )

    async def _on_human_review(stage: dict):
        # Manual gate: in this HTTP build we represent the human review as a
        # required acknowledgement payload. A real UI would block until the
        # user confirms. Here we return a structured pending marker so the
        # caller knows a human step is expected.
        return {
            "stage_id": stage.get("id"),
            "status": "pending_human_review",
        }

    try:
        result = await run_sop(
            sop_slug=body.sop_slug,
            inputs=body.inputs,
            on_human_review=_on_human_review,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    _, record_usage = _get_metering()
    if record_usage is not None:
        record_usage(
            skill_slug=body.sop_slug,
            caller_user=body.caller_user,
            industry=body.industry,
            mode="sop",
            outcome=None,
        )
    return result
