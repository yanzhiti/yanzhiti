# -*- coding: utf-8 -*-
"""CLI: 自进化闭环 / 红队对抗 / 元认知 / Cynefin 路由（借鉴 XINGZIERAI51）。

子命令：
  yanzhiti evolve         运行一轮 AEGIS 自进化闭环（蒸馏→红队门禁→落盘→剪枝）
  yanzhiti redteam TEXT   对一段方案/回答做红队脆弱度审查
  yanzhiti meta TEXT      对一条候选答案做元认知诊断（满意即停 / 升级人类）
  yanzhiti cynefin TEXT   判别请求的问题域并给出专家路由建议

这些能力默认关闭，需先在 config.json 的 agents.expert_routing 开启对应开关。
"""

from __future__ import annotations

import click


@click.group(name="evolve")
def evolve_group() -> None:
    """自进化闭环与质量门禁工具。"""


@evolve_group.command(name="run")
@click.option("--agent", default="default", help="目标 agent id")
@click.option("--dry-run", is_flag=True, help="只蒸馏不落盘")
def evolve_run(agent: str, dry_run: bool) -> None:
    """运行一轮 AEGIS 自进化闭环。"""
    from ..config import load_config
    from ..config.utils import get_workspace_dir
    from ..agents.evolution.aegis import AegisLoop, EvolveProposal

    cfg = load_config().agents.expert_routing
    if not cfg.enable_auto_evolve:
        click.echo("⚠ expert_routing.enable_auto_evolve 未开启，仅做演示蒸馏。")
    ws = get_workspace_dir(agent)
    skills_dir = ws / "skills"

    def _distill():
        # 真实蒸馏（移植自 xingzierai-evoplatform Kappa）：从经验库成功轨迹提炼经验包。
        # 仅当 enable_auto_evolve 开启时启用；否则保留占位 demo 蒸馏。
        if cfg.enable_auto_evolve and not dry_run:
            try:
                from ..agents.evolution.kappa import KappaDistiller

                proposals = KappaDistiller(agent=agent).distill_proposals()
                if proposals:
                    click.echo(f"  KappaDistiller 蒸馏出 {len(proposals)} 个候选经验包。")
                    return proposals
                click.echo("  KappaDistiller：经验库暂无足够成功轨迹，回退占位蒸馏。")
            except Exception as e:  # noqa: BLE001
                click.echo(f"  KappaDistiller 蒸馏失败，回退占位蒸馏: {e}")
        # 演示蒸馏：从当前 SKILL.md 抽一条候选改进（实际应来自运行经验）。
        proposal = EvolveProposal(
            skill_dir=str(skills_dir),
            new_content="# (auto) distilled improvement placeholder\n",
            note="aegis demo distill",
        )
        return [proposal] if not dry_run else []

    loop = AegisLoop(distiller=_distill)
    outcomes = loop.run_once()
    if not outcomes:
        click.echo("无候选改进（蒸馏为空或 dry-run）。")
        return
    for o in outcomes:
        status = "已落盘" if o.applied else ("打回" if o.rejected else "跳过")
        click.echo(f"- {status}: version={o.version} reason={o.reason}")


@evolve_group.command(name="redteam")
@click.argument("text", type=str)
def redteam(text: str) -> None:
    """对一段方案/回答做红队脆弱度审查。"""
    from ..config import load_config
    from ..agents.red_team import RedTeamCritic

    cfg = load_config().agents.expert_routing
    if not cfg.enable_red_team:
        click.echo("⚠ expert_routing.enable_red_team 未开启，使用默认阈值演示。")
    critic = RedTeamCritic(threshold=cfg.red_team_threshold)
    res = critic.attack(text)
    click.echo(f"verdict={res.verdict.value} score={res.score:.2f}")
    for f in res.findings:
        click.echo(f"  finding: {f}")
    for s in res.suggestions:
        click.echo(f"  suggestion: {s}")


@evolve_group.command(name="meta")
@click.argument("text", type=str)
@click.option("--confidence", default=0.5, type=float, help="候选答案置信度 [0,1]")
@click.option("--coverage", default=0.5, type=float, help="需求覆盖度 [0,1]")
def meta(text: str, confidence: float, coverage: float) -> None:
    """对一条候选答案做元认知诊断。"""
    from ..agents.meta_cognition import advise

    d = advise(confidence=confidence, coverage=coverage, text=text)
    click.echo(f"satisfice={d.satisfice} escalate={d.escalate}")
    for r in d.reasons:
        click.echo(f"  reason: {r}")


@evolve_group.command(name="cynefin")
@click.argument("text", type=str)
def cynefin(text: str) -> None:
    """判别请求的问题域并给出专家路由建议。"""
    from ..agents.cynefin import classify

    r = classify(text)
    click.echo(f"domain={r.domain.value} confidence={r.confidence:.2f} method={r.method}")
    click.echo(f"signals={r.signals}")


__all__ = ["evolve_group"]
