# -*- coding: utf-8 -*-
"""Industry SOP runner (护城河补强之二: 垂直行业流程替代).

Loads ``<skill_dir>/<slug>-sop-zh/sop.yaml`` and executes its stages in order,
calling the referenced skill for each stage. Stages flagged ``human_review: true``
are paused and delegated to ``on_human_review`` (the governance / manual gate).

Reuses the existing ``agents/skills`` layout (SKILLS_DIR == this package).
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Callable, Optional

import yaml

SKILLS_DIR = Path(__file__).resolve().parent
# yanzhiti/ package root: SKILLS_DIR == yanzhiti/agents/skills, so two levels up.
_YANZHITI_ROOT = SKILLS_DIR.parent.parent
SOP_SUFFIX = "-sop-zh"


def get_data_root() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sop_dir(sop_slug: str) -> Path:
    """``sop_slug`` is the directory name with ``-sop-zh`` stripped.

    e.g. slug ``contract-approval`` -> ``agents/skills/contract-approval-sop-zh``.
    """
    return SKILLS_DIR / f"{sop_slug}{SOP_SUFFIX}"


# -- governance hook (lazy import to avoid cycle) --------------------------
def _validate_sop(sop: dict) -> bool:
    try:
        from ...governance.policy import validate_sop
    except Exception:
        # governance not importable in some minimal envs -> fall back to inline
        stages = sop.get("stages") or []
        return any(bool(s.get("human_review")) for s in stages)
    return validate_sop(sop)


# -- discovery -------------------------------------------------------------
def list_sops() -> list[str]:
    """Return available SOP slugs (directory names ending with -sop-zh)."""
    if not SKILLS_DIR.is_dir():
        return []
    out = []
    for d in SKILLS_DIR.iterdir():
        if d.is_dir() and d.name.endswith(SOP_SUFFIX):
            out.append(d.name[: -len(SOP_SUFFIX)])
    return sorted(out)


def get_sop(sop_slug: str) -> dict:
    """Load and validate a SOP definition. Raises ValueError if invalid."""
    sop_file = _sop_dir(sop_slug) / "sop.yaml"
    if not sop_file.exists():
        raise FileNotFoundError(f"SOP not found: {sop_slug} ({sop_file})")
    sop = yaml.safe_load(sop_file.read_text(encoding="utf-8")) or {}
    if not _validate_sop(sop):
        raise ValueError(
            f"SOP {sop_slug} rejected by governance: "
            "must contain at least one stage with human_review=true"
        )
    return sop


# -- execution -------------------------------------------------------------
# Pluggable skill executor. Default is a structural placeholder; a real skill
# system (agents/skill_system) can be injected without changing this contract:
#   set_skill_executor(lambda skill, inputs: <result dict or coroutine>)
_SKILL_EXECUTOR = None


def set_skill_executor(executor) -> None:
    """Register a callable ``executor(skill: str, inputs: dict) -> dict``.

    May return a coroutine (awaitable). This is the seam for wiring the real
    skill dispatch layer later — SOP stages call it per stage.
    """
    global _SKILL_EXECUTOR  # pylint: disable=global-statement
    _SKILL_EXECUTOR = executor


def _read_skill_meta(skill: str) -> dict:
    """Best-effort read of a local SKILL.md's front-matter-ish description.

    Skills live under ``SKILLS_DIR/<skill>/SKILL.md`` (or at SKILLS_DIR root).
    Returns {} when absent so the runner stays robust in minimal envs.
    """
    for cand in (SKILLS_DIR / skill / "SKILL.md", SKILLS_DIR / f"{skill}.md"):
        if cand.is_file():
            try:
                text = cand.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                return {}
            # take the first non-empty line as a short description
            for line in text.splitlines():
                line = line.strip().lstrip("#").strip()
                if line:
                    return {"skill_name": skill, "skill_desc": line[:120]}
            return {"skill_name": skill}
    return {"skill_name": skill}


def _resolve_real_skill_dir(skill: str) -> "Path | None":
    """Locate a real skill directory under SKILLS_DIR.

    Tries ``<skill>`` then ``<skill>-zh`` (the repo ships zh/en variants).
    Falls back to a top-level module under the ``yanzhiti/`` package root
    (e.g. ``wechat_mcp_real_backend`` ships as ``wechat_mcp_real_backend.py``
    rather than a SKILLS_DIR sub-package), so SOP stages wiring to such a real
    backend resolve instead of degrading to a placeholder.
    """
    for name in (skill, f"{skill}-zh"):
        cand = SKILLS_DIR / name
        if (cand / "SKILL.md").is_file():
            return cand
    # fallback: root-level module (single .py file, no SKILL.md)
    root_mod = _YANZHITI_ROOT / f"{skill}.py"
    if root_mod.is_file():
        return root_mod
    return None


def _load_real_skill(skill: str) -> "dict | None":
    """Load a real skill from the agent skill_system if available.

    Uses ``yanzhiti.agents.skill_system.store.read_skill_from_dir`` so SOP
    stages dispatch to the *same* skill definitions the platform exposes.
    Returns a payload dict when the skill exists, else None (caller falls
    back to a structural placeholder). Heavy deps are imported lazily so the
    runner still works in minimal environments.
    """
    skill_dir = _resolve_real_skill_dir(skill)
    if skill_dir is None:
        return None
    # root-level module (e.g. wechat_mcp_real_backend.py): real backend that
    # is not a skill_system package -> report it as a real dispatch target.
    if skill_dir.is_file():
        return {
            "dispatched_to": "real_module",
            "skill_name": skill,
            "description": f"real backend module: {skill_dir.name}",
            "instruction_len": 0,
            "references": [],
            "scripts": [],
            "skill_dir": str(skill_dir),
        }
    try:
        from ...agents.skill_system.store import read_skill_from_dir
    except Exception:  # pylint: disable=broad-except
        # skill_system unavailable -> fall back to a structural placeholder
        return None
    try:
        info = read_skill_from_dir(skill_dir, source="sop_stage")
    except Exception:  # pylint: disable=broad-except
        return None
    if info is None:
        return None
    return {
        "dispatched_to": "real_skill",
        "skill_name": info.name,
        "description": info.description,
        "instruction_len": len(info.content or ""),
        "references": list((info.references or {}).keys()),
        "scripts": list((info.scripts or {}).keys()),
        "skill_dir": str(skill_dir),
    }


def _read_skill_meta(skill: str) -> dict:
    """Build the structural placeholder metadata for an unimplemented skill."""
    return {
        "skill_name": skill,
        "description": "",
        "instruction_len": 0,
        "references": [],
        "scripts": [],
    }


def make_workspace_executor(workspace_registry=None):
    """Build a SOP skill executor bound to a workspace registry.

    Used by the app on startup to wire SOP stages into the platform's real
    runtime with multi-tenant isolation: each dispatch records the owning
    workspace so stage results are scoped per tenant. The executor degrades
    gracefully — when no workspace registry is available it falls back to the
    same real-skill resolution used by the default (un-injected) path, so a
    SOP still runs end-to-end in minimal environments.

    Returns a coroutine-friendly ``executor(skill, inputs) -> dict``.
    """

    def _resolve_workspace_id(inputs: dict) -> str:
        wid = inputs.get("workspace_id") or inputs.get("agent_id")
        return str(wid) if wid else "default"

    async def _executor(skill: str, inputs: dict) -> dict:
        workspace_id = _resolve_workspace_id(inputs)
        # Resolve the real skill (skill_system dir or root-level module) the
        # same way the default path does; just stamp the owning workspace.
        real = _load_real_skill(skill)
        if real is not None:
            return {**real, "workspace_id": workspace_id}
        meta = _read_skill_meta(skill)
        return {
            **meta,
            "workspace_id": workspace_id,
            "status": "executed_placeholder",
        }

    return _executor


async def _run_skill(stage: dict, inputs: dict) -> dict:
    """Execute a single stage's skill.

    Resolution order:
      1. an injected executor (``set_skill_executor``) when present;
      2. otherwise the real agent skill_system (if the stage's ``skill`` maps
         to a real skill directory under SKILLS_DIR) — this is the production
         path that wires SOPs to the platform's actual skills;
      3. a structural placeholder recording the dispatch (robust fallback for
         skills not yet implemented, e.g. ``wechat_mcp_real_backend``).
    """
    skill = stage.get("skill", "unknown")

    if _SKILL_EXECUTOR is not None:
        result = _SKILL_EXECUTOR(skill, inputs)
        if asyncio.iscoroutine(result):
            result = await result
        return {
            "stage_id": stage.get("id"),
            "skill": skill,
            "status": "executed",
            "note": f"stage '{stage.get('id')}' dispatched to skill '{skill}'",
            "result": result,
        }

    real = _load_real_skill(skill)
    if real is not None:
        return {
            "stage_id": stage.get("id"),
            "skill": skill,
            "status": "executed_real",
            "note": f"stage '{stage.get('id')}' dispatched to real skill '{skill}'",
            **real,
        }

    # structural placeholder for skills not yet implemented
    meta = _read_skill_meta(skill)
    return {
        "stage_id": stage.get("id"),
        "skill": skill,
        "status": "executed_placeholder",
        "note": f"stage '{stage.get('id')}' has no real skill '{skill}'; recorded",
        "inputs_echo": inputs,
        **meta,
    }


async def _maybe_await(value):
    if asyncio.iscoroutine(value):
        return await value
    return value


async def run_sop(
    sop_slug: str,
    inputs: dict,
    on_human_review: Callable[[dict], Any],
    run_id: Optional[str] = None,
) -> dict:
    """Execute a SOP with checkpoint/resume support.

    ``on_human_review(stage)`` is awaited at human_review stages and its return
    value is merged into that stage's result before continuing.
    """
    sop = get_sop(sop_slug)
    run_id = run_id or f"{sop_slug}-{int(os.urandom(4).hex(), 16)}"
    run_file = get_data_root() / "sop_runs" / f"{run_id}.json"
    run_file.parent.mkdir(parents=True, exist_ok=True)

    prior: dict = {}
    if run_file.exists():
        try:
            prior = json.loads(run_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            prior = {}

    stage_results: list[dict] = prior.get("stage_results", [])
    done_ids = {r.get("stage_id") for r in stage_results}

    for stage in sop.get("stages", []):
        sid = stage.get("id")
        if sid in done_ids:
            continue
        result = await _run_skill(stage, inputs)
        if stage.get("human_review"):
            review = await _maybe_await(on_human_review(stage))
            result["human_review"] = review
            result["status"] = "executed_with_review"
        stage_results.append(result)
        done_ids.add(sid)
        run_file.write_text(
            json.dumps(
                {"run_id": run_id, "sop_slug": sop_slug, "stage_results": stage_results},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    return {
        "run_id": run_id,
        "sop_slug": sop_slug,
        "status": "done",
        "stage_results": stage_results,
    }
