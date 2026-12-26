# -*- coding: utf-8 -*-
"""行业专家一键分发器（对标 agency-agents-zh 的 convert.sh / install.sh）。

功能：
  1. 读取 ``experts.yaml`` 中的专家定义；
  2. 把每个专家渲染为独立的 ``SKILL.md``；
  3. 分发（适配格式）到外部宿主目录：
     - Claude Code  -> 项目根 ``.claude/skills/<id>/SKILL.md``
     - Cursor       -> ``.cursor/rules/<id>.mdc``
     - Trae         -> ``.trae/rules/<id>.md``
     - WorkBuddy    -> ``.workbuddy/skills/<id>/SKILL.md``

用法：
  python expert_dispatch.py --list
  python expert_dispatch.py --render           # 仅生成 YanZhiTi 内部 SKILL.md
  python expert_dispatch.py --host claude,cursor,trae,workbuddy \
        --target /path/to/project [--only marketing-xiaohongshu]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

# 当前文件所在目录（industry-experts-zh）
HERE = Path(__file__).resolve().parent
EXPERTS_YAML = HERE / "experts.yaml"


# ---------------------------------------------------------------------------
# 数据加载
# ---------------------------------------------------------------------------
def load_experts(path: Path = EXPERTS_YAML) -> List[Dict[str, Any]]:
    """读取专家库 YAML。

    Args:
        path: experts.yaml 路径。

    Returns:
        专家字典列表。
    """
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data.get("experts", [])


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def render_skill_md(expert: Dict[str, Any]) -> str:
    """把一个专家渲染为 YanZhiTi 风格的 SKILL.md。

    Args:
        expert: 单个专家定义字典。

    Returns:
        渲染后的 Markdown 文本。
    """
    wf = "\n".join(f"  {i+1}. {s}" for i, s in enumerate(expert.get("workflow", [])))
    guard = expert.get("guardrail", "须人工复核关键结论。")
    return (
        f"---\n"
        f"name: {expert['id']}\n"
        f"description: {expert['name']}——{expert['role']} "
        f"触发场景：{expert.get('when_to_use', '')}\n"
        f"---\n\n"
        f"# {expert['name']}\n\n"
        f"> 身份：{expert['role']}\n\n"
        f"## 何时激活\n{expert.get('when_to_use', '')}\n\n"
        f"## 标准工作流\n{wf}\n\n"
        f"## 交付物\n{expert.get('deliverable', '专家结论。')}\n\n"
        f"## 治理铁律（YanZhiTi 强制）\n"
        f"- {guard}\n"
        f"- AI 仅提供参考，关键决策须人工确认。\n"
    )


def render_cursor_mdc(expert: Dict[str, Any]) -> str:
    """渲染为 Cursor 的 .mdc 规则文件。"""
    wf = "\n".join(f"{i+1}. {s}" for i, s in enumerate(expert.get("workflow", [])))
    return (
        f"---\n"
        f"description: {expert['name']}\n"
        f"globs: \"**\"\n"
        f"alwaysApply: false\n"
        f"---\n\n"
        f"# {expert['name']}\n{expert['role']}\n\n"
        f"当 {expert.get('when_to_use','')} 时，以本专家身份工作：\n{wf}\n\n"
        f"铁律：{expert.get('guardrail','人工复核')}\n"
    )


def render_trae_md(expert: Dict[str, Any]) -> str:
    """渲染为 Trae 的 rules .md 文件。"""
    wf = "\n".join(f"{i+1}. {s}" for i, s in enumerate(expert.get("workflow", [])))
    return (
        f"# {expert['name']}\n\n"
        f"{expert['role']}\n\n"
        f"触发：{expert.get('when_to_use','')}\n\n"
        f"工作流：\n{wf}\n\n"
        f"铁律：{expert.get('guardrail','人工复核')}\n"
    )


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------
HOST_WRITERS = {
    "claude": ("claude/skills", lambda e: (f"{e['id']}/SKILL.md", render_skill_md(e))),
    "cursor": ("cursor/rules", lambda e: (f"{e['id']}.mdc", render_cursor_mdc(e))),
    "trae": ("trae/rules", lambda e: (f"{e['id']}.md", render_trae_md(e))),
    "workbuddy": ("workbuddy/skills", lambda e: (f"{e['id']}/SKILL.md", render_skill_md(e))),
}


def dispatch(experts: List[Dict[str, Any]], hosts: List[str],
             target: Path, only: str | None = None) -> None:
    """把专家分发到指定宿主目录。

    Args:
        experts: 专家列表。
        hosts: 宿主名列表（claude/cursor/trae/workbuddy）。
        target: 目标项目根目录。
        only: 仅分发指定 id（可选）。
    """
    for expert in experts:
        if only and expert["id"] != only:
            continue
        for host in hosts:
            if host not in HOST_WRITERS:
                print(f"[跳过] 未知宿主: {host}")
                continue
            rel_dir, writer = HOST_WRITERS[host]
            rel_path, content = writer(expert)
            out = target / rel_dir / rel_path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(content, encoding="utf-8")
            print(f"[分发] {host:9s} <- {expert['id']:28s} -> {out}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="行业专家一键分发器")
    parser.add_argument("--list", action="store_true", help="列出全部专家")
    parser.add_argument("--render", action="store_true",
                        help="仅渲染 YanZhiTi 内部 SKILL.md 到 ./generated")
    parser.add_argument("--host", default="",
                        help="逗号分隔宿主: claude,cursor,trae,workbuddy")
    parser.add_argument("--target", default=".", help="目标项目根目录")
    parser.add_argument("--only", default=None, help="仅处理指定专家 id")
    args = parser.parse_args(argv)

    experts = load_experts()

    if args.list:
        for e in experts:
            print(f"  {e['id']:28s} [{e['domain']:12s}] {e['name']}")
        print(f"\n共 {len(experts)} 个专家。")
        return 0

    if args.render:
        gen = HERE / "generated"
        for e in experts:
            if args.only and e["id"] != args.only:
                continue
            out = gen / f"{e['id']}.md"
            out.write_text(render_skill_md(e), encoding="utf-8")
            print(f"[渲染] {e['id']} -> {out}")
        return 0

    if args.host:
        hosts = [h.strip() for h in args.host.split(",") if h.strip()]
        dispatch(experts, hosts, Path(args.target).resolve(), args.only)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
