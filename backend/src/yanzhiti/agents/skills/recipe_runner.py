# -*- coding: utf-8 -*-
"""Recipe 配方层（DiffSynth-WebUI 范式移植）。

借鉴 DiffSynth-WebUI 的配方思想：把高频任务的目标模板、输入参数、
默认值与执行引擎打包成一份 ``*.recipe.yaml``，用户"选配方 → 填参数
（其余保持默认）→ 跑通"，无需每次重新描述任务。

查找顺序（同名时用户目录覆盖内置）：

1. 内置 ``agents/skills/recipes/*.recipe.yaml``
2. 用户 ``~/.yanzhiti/recipes/*.recipe.yaml``

引擎分发：

- ``pipeline`` → :mod:`pipeline_runner`（多阶段流水线）
- ``sop``      → :mod:`sop_runner`（行业 SOP）
- ``skill``    → 结构化分发给单个技能（记录调度结果）

``to_cron_payload`` 把配方实例化为既有定时任务的创建参数，
不深度耦合具体 cron 实现。
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Optional

import yaml

SKILLS_DIR = Path(__file__).resolve().parent
BUILTIN_RECIPES_DIR = SKILLS_DIR / "recipes"
RECIPE_SUFFIX = ".recipe.yaml"

ENGINES = {"pipeline", "sop", "skill"}


def _user_recipes_dir() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    d = root / "recipes"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------------------
# discovery / validation
# ---------------------------------------------------------------------------
def list_recipes() -> list[str]:
    names: dict[str, Path] = {}
    for base in (BUILTIN_RECIPES_DIR, _user_recipes_dir()):
        if not base.is_dir():
            continue
        for f in sorted(base.glob(f"*{RECIPE_SUFFIX}")):
            names[f.name[: -len(RECIPE_SUFFIX)]] = f
    return sorted(names)


def get_recipe(name: str) -> dict:
    name = name.removesuffix(RECIPE_SUFFIX)
    user_file = _user_recipes_dir() / f"{name}{RECIPE_SUFFIX}"
    builtin_file = BUILTIN_RECIPES_DIR / f"{name}{RECIPE_SUFFIX}"
    path = user_file if user_file.exists() else builtin_file
    if not path.exists():
        raise FileNotFoundError(f"Recipe not found: {name}")
    spec = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    validate_recipe(spec)
    return spec


def validate_recipe(spec: dict) -> None:
    if not spec.get("name"):
        raise ValueError("recipe missing 'name'")
    engine = spec.get("engine", "skill")
    if engine not in ENGINES:
        raise ValueError(
            f"recipe.engine must be one of {sorted(ENGINES)}, got {engine!r}",
        )
    if not spec.get("target"):
        raise ValueError("recipe missing 'target'")
    if not str(spec.get("goal_template") or "").strip():
        raise ValueError("recipe missing 'goal_template'")


# ---------------------------------------------------------------------------
# rendering & dispatch
# ---------------------------------------------------------------------------
def render_inputs(spec: dict, inputs: Optional[dict]) -> dict:
    """Fill declared defaults and verify required params."""
    declared = spec.get("inputs") or {}
    merged: dict[str, Any] = {}
    for key, rule in declared.items():
        if isinstance(rule, dict):
            merged[key] = rule.get("default")
        else:  # 简写：topic: AI
            merged[key] = rule
    for key, value in (inputs or {}).items():
        merged[key] = value
    for key, rule in declared.items():
        required = rule.get("required") if isinstance(rule, dict) else False
        if required and not merged.get(key):
            raise ValueError(f"recipe input '{key}' is required")
    return merged


def render_goal(spec: dict, inputs: Optional[dict]) -> str:
    goal = str(spec.get("goal_template", ""))
    for key, value in render_inputs(spec, inputs).items():
        goal = goal.replace("{" + key + "}", str(value))
    leftover = re.findall(r"\{([a-zA-Z_]\w*)\}", goal)
    if leftover:
        raise ValueError(f"unresolved recipe placeholders: {leftover}")
    return goal


async def run_recipe(
    name: str,
    inputs: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> dict:
    """按配方执行：渲染目标 → 分发到对应引擎。"""
    spec = get_recipe(name)
    engine = spec.get("engine", "skill")
    target = spec["target"]
    merged_inputs = render_inputs(spec, inputs)

    if engine == "pipeline":
        from .pipeline_runner import run_pipeline

        result = await run_pipeline(
            target,
            {**merged_inputs, "goal": render_goal(spec, inputs)},
            run_id=run_id,
        )
        return {"recipe": name, "engine": engine, **result}

    if engine == "sop":
        from .sop_runner import run_sop

        async def _on_review(stage: dict):
            return {
                "stage_id": stage.get("id"),
                "status": "pending_human_review",
            }

        result = await run_sop(
            target,
            merged_inputs,
            on_human_review=_on_review,
            run_id=run_id,
        )
        return {"recipe": name, "engine": engine, **result}

    # engine == "skill": 结构化分发记录（真实 LLM 执行由会话层接管）
    from .sop_runner import _load_real_skill

    real = _load_real_skill(target)
    return {
        "recipe": name,
        "engine": engine,
        "goal": render_goal(spec, inputs),
        "dispatch": real or {"skill_name": target, "status": "not_found"},
    }


async def start_recipe_background(
    name: str,
    inputs: Optional[dict] = None,
    run_id: Optional[str] = None,
) -> dict:
    """后台启动 pipeline 引擎配方（进度走 SSE 订阅）。

    sop/skill 引擎执行很快，保持同步路径即可。
    """
    spec = get_recipe(name)
    if spec.get("engine", "skill") != "pipeline":
        raise ValueError(
            "only pipeline-engine recipes support background start",
        )
    from .pipeline_runner import start_pipeline_background

    merged_inputs = render_inputs(spec, inputs)
    started = await start_pipeline_background(
        spec["target"],
        {**merged_inputs, "goal": render_goal(spec, inputs)},
        run_id=run_id,
    )
    return {"recipe": name, **started}


def to_cron_payload(
    name: str,
    inputs: Optional[dict] = None,
) -> dict[str, Any]:
    """把配方实例化为定时任务创建参数（供 cron 技能/前端消费）。"""
    spec = get_recipe(name)
    schedule = spec.get("schedule") or {}
    return {
        "task_name": spec.get("display_name") or spec["name"],
        "cron": schedule.get("cron", ""),
        "enabled": bool(schedule.get("enabled", False)),
        "prompt": render_goal(spec, inputs),
        "meta": {
            "kind": "yanzhiti.recipe",
            "recipe": spec["name"],
            "inputs": render_inputs(spec, inputs),
        },
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> None:  # pragma: no cover
    import argparse
    import asyncio
    import json

    ap = argparse.ArgumentParser(description="YanZhiTi Recipe 配方 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="列出可用配方")
    p_show = sub.add_parser("show", help="查看配方定义")
    p_show.add_argument("name")
    p_run = sub.add_parser("run", help="执行配方")
    p_run.add_argument("name")
    p_run.add_argument("--input", action="append", default=[], help="key=value")
    args = ap.parse_args()

    if args.cmd == "list":
        print("\n".join(list_recipes()))
        return
    if args.cmd == "show":
        print(yaml.safe_dump(get_recipe(args.name), allow_unicode=True))
        return
    kv = {}
    for pair in args.input:
        k, _, v = pair.partition("=")
        kv[k] = v
    result = asyncio.run(run_recipe(args.name, kv))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":  # pragma: no cover
    main()
