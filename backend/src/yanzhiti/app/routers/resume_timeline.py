# -*- coding: utf-8 -*-
# flake8: noqa: E501
"""Resume timeline API: unified replayable trajectory across checkpoints.

Aggregates task checkpoints (``.yanzhiti/checkpoints/*.json``) and
workspace checkpoints (``.checkpoints/``) into a single time-ordered
timeline so a user can see the full "who did what when" trajectory and
resume from any point. Inspired by Apache Maka's resumable workbench.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..agent_context import get_agent_for_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/resume", tags=["resume-timeline"])

TIMELINE_LIMIT_DEFAULT = 200
TIMELINE_LIMIT_MAX = 1000


def _workspace_dir(request: Request) -> str:
    agent = get_agent_for_request(request)
    if agent is not None:
        wd = getattr(agent, "workspace_dir", None)
        if wd and Path(wd).exists():
            return str(wd)
    from ...config.context import get_current_workspace_dir
    from ...constant import WORKING_DIR

    ws = get_current_workspace_dir() or WORKING_DIR
    return str(ws)


def _collect_task_checkpoints(workspace_dir: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cp_dir = Path(workspace_dir) / ".yanzhiti" / "checkpoints"
    if not cp_dir.exists():
        return events
    for f in cp_dir.glob("*.json"):
        try:
            data = json.loads(f.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        task_id = f.stem
        for step in data.get("steps", []):
            events.append(
                {
                    "source": "task_checkpoint",
                    "task_id": task_id,
                    "ts": float(step.get("ts", 0)),
                    "kind": "task_step",
                    "status": step.get("status", "done"),
                    "title": step.get("text", "")[:120],
                    "detail": step.get("text", ""),
                    "meta": step.get("meta", {}),
                    "path": str(f),
                },
            )
    return events


def _collect_workspace_checkpoints(workspace_dir: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    cp_dir = Path(workspace_dir) / ".checkpoints"
    if not cp_dir.exists():
        return events
    for f in cp_dir.glob("*.meta.json"):
        try:
            meta = json.loads(f.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        events.append(
            {
                "source": "workspace_checkpoint",
                "task_id": meta.get("id", f.stem),
                "ts": float(meta.get("created_at", 0)),
                "kind": "workspace_snapshot",
                "status": "snapshot",
                "title": meta.get("label", "") or meta.get("id", ""),
                "detail": json.dumps(meta, ensure_ascii=False),
                "meta": meta,
                "path": str(f),
            },
        )
    return events


def _collect_dag_checkpoints(workspace_dir: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for f in Path(workspace_dir).rglob("flow.state.json"):
        try:
            data = json.loads(f.read_text("utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        nodes = data.get("nodes", {}) if isinstance(data, dict) else {}
        for name, state in nodes.items():
            ts = 0.0
            if isinstance(state, dict):
                ts = float(state.get("updated_at") or state.get("ts") or 0)
            events.append(
                {
                    "source": "dag_checkpoint",
                    "task_id": f.parent.name,
                    "ts": ts,
                    "kind": "dag_node",
                    "status": (state.get("status", "unknown") if isinstance(state, dict) else "unknown"),
                    "title": name,
                    "detail": json.dumps(state, ensure_ascii=False)[:500] if state else "",
                    "meta": state if isinstance(state, dict) else {},
                    "path": str(f),
                },
            )
    return events


@router.get(
    "/timeline",
    summary="Unified resumable trajectory across all checkpoints",
)
async def get_timeline(
    request: Request,
    limit: int = TIMELINE_LIMIT_DEFAULT,
) -> dict[str, Any]:
    """Return a time-ordered timeline merging task / workspace / DAG checkpoints.

    This is the single endpoint the resume-timeline UI renders. Each entry
    has ``source``, ``ts``, ``kind``, ``title``, ``status`` so the UI can
    group and colour by source.
    """
    if limit < 1 or limit > TIMELINE_LIMIT_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"limit must be in [1, {TIMELINE_LIMIT_MAX}]",
        )
    ws = _workspace_dir(request)
    events = (
        _collect_task_checkpoints(ws)
        + _collect_workspace_checkpoints(ws)
        + _collect_dag_checkpoints(ws)
    )
    events.sort(key=lambda e: e.get("ts", 0))
    by_source: dict[str, int] = {}
    for e in events:
        by_source[e["source"]] = by_source.get(e["source"], 0) + 1
    return {
        "workspace_dir": ws,
        "generated_at": time.time(),
        "total": len(events),
        "by_source": by_source,
        "timeline": events[-limit:],
    }


@router.get(
    "/task/{task_id}",
    summary="Full step log for one task checkpoint",
)
async def get_task_detail(
    request: Request,
    task_id: str,
) -> dict[str, Any]:
    """Return the raw step log of a single task checkpoint for resume."""
    ws = _workspace_dir(request)
    path = Path(ws) / ".yanzhiti" / "checkpoints" / f"{task_id}.json"
    if not path.exists():
        raise HTTPException(status_code=404, detail="task checkpoint not found")
    try:
        data = json.loads(path.read_text("utf-8"))
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=500,
            detail=f"corrupt checkpoint: {exc}",
        ) from exc
    return {"task_id": task_id, "path": str(path), "data": data}
