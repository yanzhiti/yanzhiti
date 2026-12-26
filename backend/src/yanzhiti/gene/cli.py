# -*- coding: utf-8 -*-
"""CLI for the Digital Gene Engineering subsystem.

Subcommands:
  incubate          hatch a self-contained gene_package from a domain preset
  ingest-evolution  fold a child's evolved delta back into the platform gene
  gene-status       show the current gene library / evolution report
  gene-dashboard    render the evolution-metrics dashboard (the 'deception' bridge)
  gene-wizard       launch the interactive domain-preset hatching wizard (TUI)
  presets           list available domain presets (the democratization wizard)
"""

from __future__ import annotations

import json
import sys

import click

from . import (
    GaaSService,
    OntologyStore,
    incubate_and_deliver,
    presets_info,
)
from .incubate import deliver, incubate
from .runtime import GeneRuntime
from .store import OntologyStore
from .bridge_xingzierai import (  # 跨仓库对接 XINGZIERAI agent_evolving
    build_evolution_delta,
    push_to_xingzierai,
    pull_and_redeliver,
    bridge_enabled,
)


@click.group(name="gene")
def gene_group() -> None:
    """数字基因工程：孵化、交付、进化、变现基因。"""


@gene_group.command("presets")
def cmd_presets() -> None:
    """List available domain presets for one-flag incubation."""
    for p in presets_info():
        click.echo(f"{p['domain']:<10} {p['label']:<14} {p['description']}")


@gene_group.command("incubate")
@click.option("--child", required=True, help="Child application / tenant id")
@click.option(
    "--domain",
    default="generic",
    show_default=True,
    help="Domain preset: generic|eda|finance|medical",
)
@click.option("--out", default=".", show_default=True, help="Output directory")
@click.option(
    "--enforce/--no-enforce",
    "enforce",
    default=True,
    help="Enforce the constitution at child startup",
)
def cmd_incubate(child: str, domain: str, out: str, enforce: bool) -> None:
    """Incubate a gene_package for a child app."""
    try:
        summary = incubate_and_deliver(
            child=child, domain=domain, out=out, enforce_constitution=enforce
        )
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))
    click.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@gene_group.command("ingest-evolution")
@click.option("--parent", "parent", required=True, help="Platform gene.json path")
@click.option("--delta", "delta", required=True, help="evolved_delta.json path")
@click.option("--out", default=".", show_default=True, help="Merged gene output dir")
def cmd_ingest(parent: str, delta: str, out: str) -> None:
    """Fold a child's evolution delta into the platform gene (Lamarckian)."""
    try:
        delta_data = json.loads(open(delta, encoding="utf-8").read())
        svc = GaaSService()
        merged = svc.ingest_evolution(parent, delta_data, out)
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))
    rep = merged.report()
    click.echo(json.dumps(rep, ensure_ascii=False, indent=2))


@gene_group.command("gene-status")
@click.option("--gene", "gene_path", required=True, help="gene.json to inspect")
def cmd_status(gene_path: str) -> None:
    """Show the gene library report."""
    try:
        store = OntologyStore.load(gene_path)
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))
    click.echo(json.dumps(store.report(), ensure_ascii=False, indent=2))


@gene_group.command("gaas-subscribe")
@click.option("--tenant", required=True, help="Tenant id")
@click.option("--domain", default="generic", show_default=True)
@click.option("--out", default=".", show_default=True)
@click.option(
    "--plan", default="standard", show_default=True,
    type=click.Choice(["free", "standard", "enterprise"]),
)
def cmd_gaas_subscribe(tenant: str, domain: str, out: str, plan: str) -> None:
    """Subscribe a tenant to a gene package (GaaS: use, not own)."""
    svc = GaaSService(registry_path=str(__import__("pathlib").Path(out) / ".gaas_registry.json"))
    sub = svc.subscribe(tenant=tenant, domain=domain, out=out, plan=plan)
    click.echo(json.dumps(sub.to_dict(), ensure_ascii=False, indent=2))


@gene_group.command("gaas-report")
@click.option("--registry", "registry", required=True, help="GaaS registry json")
def cmd_gaas_report(registry: str) -> None:
    """Show aggregated GaaS metering / billing report."""
    svc = GaaSService(registry_path=registry)
    click.echo(json.dumps(svc.report(), ensure_ascii=False, indent=2))


@gene_group.command("gene-dashboard")
@click.option("--gene", "gene_path", required=True, help="gene.json to analyse")
@click.option("--delta", "delta", default=None, help="optional evolved_delta.json")
def cmd_dashboard(gene_path: str, delta: str | None) -> None:
    """Render the evolution-metrics dashboard.

    Makes the invisible self-improving gene *visible*: per-rule usage, success
    rate and priority — the bridge across the 'deception' phase of the curve.
    """
    try:
        store = OntologyStore.load(gene_path)
        if delta:
            data = json.loads(open(delta, encoding="utf-8").read())
            from .gaas import _dna_from_delta

            evolved = OntologyStore(dna=_dna_from_delta(data, store.dna.domain))
            store = store.merge(evolved)
        metrics = store.evolution_metrics()
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))

    try:
        from rich.console import Console
        from rich.table import Table

        console = Console()
        console.print(f"[bold #68d391]基因进化仪表盘 · {metrics['domain']}[/]")
        console.print(
            f"总调用 {metrics['total_uses']} · 成功 {metrics['total_success']} · "
            f"成功率 {metrics['overall_success_rate']:.1%} · "
            f"实体 {metrics['entities']} · 关系 {metrics['relations']}"
        )
        table = Table(show_lines=True)
        for col in ("规则 ID", "名称", "调用", "成功", "成功率", "优先级", "触发"):
            table.add_column(col)
        for r in metrics["rules"]:
            table.add_row(
                r["id"], r["name"], str(r["uses"]), str(r["success"]),
                f"{r['success_rate']:.1%}", str(r["priority"]), r["when"],
            )
        console.print(table)
    except ImportError:
        # rich not available: fall back to JSON.
        click.echo(json.dumps(metrics, ensure_ascii=False, indent=2))


@gene_group.command("gene-wizard")
@click.option("--out", default=".", show_default=True, help="Output directory")
def cmd_wizard(out: str) -> None:
    """Launch the interactive domain-preset hatching wizard (TUI)."""
    try:
        from yanzhiti.cli.tui.widgets.gene_wizard import run_wizard

        summary = run_wizard(out=out)
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))
    if summary is None:
        click.echo("已取消")
        return
    click.echo(json.dumps(summary, ensure_ascii=False, indent=2))


@gene_group.command("gene-stream")
@click.option("--gene", "gene_path", required=True, help="gene.json to monitor")
@click.option("--delta", "delta", default=None, help="optional evolved_delta.json")
@click.option(
    "--interval", default=2.0, show_default=True, help="push interval (seconds)",
)
@click.option("--stdio", is_flag=True, help="Emit JSON lines to stdout instead of WS")
@click.option("--ws-port", default=8765, show_default=True, help="WebSocket port")
@click.option("--ws-host", default="127.0.0.1", show_default=True, help="WebSocket host")
def cmd_stream(gene_path, delta, interval, stdio, ws_port, ws_host) -> None:
    """Stream live evolution metrics (real-time 'deception' bridge).

    Use ``--stdio`` for pipes/CI (one JSON object per line) or omit it to start
    a zero-dependency WebSocket server that fans out ticks to dashboards.
    """
    from .realtime import (
        GeneMetricsBroadcaster,
        GeneMetricsWebSocketServer,
        StdioGeneClient,
    )

    try:
        bc = GeneMetricsBroadcaster(
            gene_path=gene_path, delta_path=delta, interval=interval
        )
        if stdio:
            StdioGeneClient(bc).run()
        else:
            srv = GeneMetricsWebSocketServer(bc, host=ws_host, port=ws_port)
            click.echo(f"WebSocket metrics server on ws://{ws_host}:{ws_port}")
            srv.run()
    except KeyboardInterrupt:  # pragma: no cover - interactive
        pass
    except Exception as exc:  # pragma: no cover - user-facing
        raise click.ClickException(str(exc))


@gene_group.command("bridge-delta")
def cmd_bridge_delta() -> None:
    """Build the evolution delta from local experience (dry-run, no push).

    Reads principle_coupling.json + experience/*.jsonl + world_model_log.jsonl
    and prints the XINGZIERAI-compatible ``{"rules":[...]}`` delta as JSON.
    """
    if not bridge_enabled():
        click.echo("[warn] YANZHITI_GENE_BRIDGE_ENABLED != 1，仅预览（不推送）")
    delta = build_evolution_delta()
    click.echo(json.dumps(delta, ensure_ascii=False, indent=2))


@gene_group.command("push-xingzierai")
@click.option("--delta-path", default=None, help="Explicit delta path (else gene_package/evolved_delta.json)")
def cmd_push(delta_path: str | None) -> None:
    """Push local evolution delta into the XINGZIERAI platform gene library.

    Requires YANZHITI_GENE_BRIDGE_ENABLED=1, XINGZIERAI_REPO and
    XINGZIERAI_PARENT_GENE to be set. Calls
    ``python -m xingzierai.agent_evolving.cli ingest_evolution`` via subprocess.
    """
    res = push_to_xingzierai(delta_path=delta_path)
    click.echo(json.dumps(res, ensure_ascii=False, indent=2))
    if not res.get("ok"):
        raise click.ClickException("push 失败，详见输出")


@gene_group.command("pull-xingzierai")
@click.option("--platform-gene", default=None, help="Platform-returned gene.json path")
def cmd_pull(platform_gene: str | None) -> None:
    """Redeliver the platform-returned gene package into the local gene_package/.

    Re-runs local ``incubate_and_deliver`` with the platform gene as parent so
    the next ``init_runtime`` loads the platform-evolved genes.
    """
    res = pull_and_redeliver(platform_gene_json=platform_gene)
    click.echo(json.dumps(res, ensure_ascii=False, indent=2))
    if not res.get("ok"):
        raise click.ClickException("pull 失败，详见输出")
