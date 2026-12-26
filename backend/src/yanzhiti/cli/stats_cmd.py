# -*- coding: utf-8 -*-
"""CLI commands for reply-approval statistics (effect dashboard v0.1)."""

from __future__ import annotations

import json
from pathlib import Path

import click

from ..app.channels.wecom import reply_stats


@click.group("stats")
def stats_group() -> None:
    """Reply approval statistics (effect dashboard)."""


@stats_group.command("summary")
@click.option("--days", default=7, show_default=True, type=int, help="Window in days.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def summary_cmd(days: int, as_json: bool) -> None:
    """Aggregate approval KPIs over the last N days."""
    metrics = reply_stats.aggregate(days=days)
    if as_json:
        click.echo(json.dumps(metrics, ensure_ascii=False, indent=2))
        return
    rate = metrics.get("adoption_rate")
    rate_txt = f"{rate * 100:.1f}%" if rate is not None else "n/a"
    click.echo(f"窗口: 近 {days} 天（数据仅存于本地 WORKING_DIR/reply_stats）")
    click.echo(f"  拟稿数:     {metrics['drafts_held']}")
    click.echo(f"  批准发送:   {metrics['approved']}")
    click.echo(f"  拒绝拦截:   {metrics['denied']}")
    click.echo(f"  采纳率:     {rate_txt}")
    click.echo(
        f"  夜间草稿:   {metrics['night_drafts']}"
        f" ({(metrics.get('night_ratio') or 0) * 100:.0f}%)"
    )
    wait = metrics.get("avg_approval_wait_min")
    click.echo(f"  平均审批等待: {wait if wait is not None else 'n/a'} 分钟")
    click.echo(f"  估算节省人工: {metrics['est_hours_saved']} 小时")
    reasons = metrics.get("denial_reasons_top5") or {}
    if reasons:
        click.echo("  拒绝原因 Top:")
        for reason, cnt in reasons.items():
            click.echo(f"    - {reason}: {cnt}")


@stats_group.command("export")
@click.option("--days", default=30, show_default=True, type=int, help="Window in days.")
@click.option(
    "--out",
    "out_path",
    required=True,
    type=click.Path(path_type=Path),
    help="CSV output path.",
)
def export_cmd(days: int, out_path: Path) -> None:
    """Export per-day rows as CSV for contract evidence / review."""
    path = reply_stats.export_csv(out_path, days=days)
    click.echo(f"✅ 已导出 {days} 天明细 → {path}")


@stats_group.command("weekly-report")
@click.option("--days", default=7, show_default=True, type=int, help="Window in days.")
def weekly_report_cmd(days: int) -> None:
    """Render the customer-facing weekly report markdown."""
    click.echo(reply_stats.render_weekly_markdown(reply_stats.aggregate(days=days)))
