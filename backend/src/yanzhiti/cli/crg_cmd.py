# -*- coding: utf-8 -*-
"""``yanzhiti crg`` — Code Review Graph CLI.

Subcommands:
    build   incrementally build / update the code graph for a repo
    impact  compute blast-radius + test-gap + risk score for changed files
    mcp     launch the CodeReview Graphs MCP server (for Claude/Codex)
"""

from __future__ import annotations

import json
from pathlib import Path

import click

from ..code_review_graph.graph_store import GraphStore
from ..code_review_graph.impact import analyze_impact
from ..code_review_graph.parser import parse_project
from ..code_review_graph.lsp_refine import refine_with_lsp, lsp_jump
from ..code_review_graph.visualize import export_html, graph_json


@click.group(name="crg", help="Code Review Graph: blast-radius-aware code review.")
@click.pass_context
def crg_group(ctx: click.Context) -> None:
    ctx.ensure_object(dict)


@crg_group.command(name="build", help="Incrementally build the code graph.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.option("--files", "-f", multiple=True, help="Only parse these files.")
def build(root: str, files: tuple[str, ...]) -> None:
    root_p = Path(root).expanduser().resolve()
    store = GraphStore.get_instance(root_p / ".yanzhiti_code_graph.db")
    if files:
        stats = parse_project(store, root_p,
                              only_files=[(root_p / f) for f in files])
    else:
        stats = parse_project(store, root_p)
    click.echo(json.dumps(stats, ensure_ascii=False))


@crg_group.command(name="impact", help="Blast-radius analysis for changed files.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.option("--files", "-f", multiple=True, required=True,
              help="Changed files (relative to root). Repeatable.")
def impact(root: str, files: tuple[str, ...]) -> None:
    root_p = Path(root).expanduser().resolve()
    store = GraphStore.get_instance(root_p / ".yanzhiti_code_graph.db")
    report = analyze_impact(store, [str(root_p / f) for f in files],
                            root=root_p)
    click.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))


@crg_group.command(name="mcp", help="Run the CodeReview Graphs MCP server.")
@click.argument("root", type=click.Path(exists=True, file_okay=False),
                default=".")
def mcp(root: str) -> None:
    from ..code_review_graph.mcp_server import main as _mcp_main

    # Re-invoke with --root so the server knows which repo to serve.
    import sys

    sys.argv = ["crg-mcp", "--root", str(Path(root).expanduser().resolve())]
    _mcp_main()


@crg_group.command(name="refine", help="Refine edges with a language server.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.option("--files", "-f", multiple=True, help="Only refine these files.")
def refine(root: str, files: tuple[str, ...]) -> None:
    root_p = Path(root).expanduser().resolve()
    store = GraphStore.get_instance(root_p / ".yanzhiti_code_graph.db")
    symbol_ids = None
    if files:
        symbol_ids = [s.id for f in files
                      for s in store.symbols_in_file(str(root_p / f))]
    added = refine_with_lsp(store, root_p, symbol_ids=symbol_ids)
    click.echo(json.dumps({"refined_edges_added": added}, ensure_ascii=False))


@crg_group.command(name="viz", help="Export an interactive D3.js graph HTML.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.argument("out", type=click.Path())
@click.option("--files", "-f", multiple=True, help="Focus on these changed files.")
def viz(root: str, out: str, files: tuple[str, ...]) -> None:
    root_p = Path(root).expanduser().resolve()
    store = GraphStore.get_instance(root_p / ".yanzhiti_code_graph.db")
    report = None
    if files:
        report = analyze_impact(store, [str(root_p / f) for f in files],
                                root=root_p)
    export_html(store, Path(out).expanduser().resolve(), report=report)
    g = store.load_full()
    click.echo(json.dumps({"path": str(Path(out).expanduser().resolve()),
                           "nodes": len(g.symbols),
                           "links": len(g.edges)}, ensure_ascii=False))


@crg_group.command(name="graph", help="Print the code graph as JSON.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.option("--files", "-f", multiple=True, help="Focus on these changed files.")
@click.option("--max-nodes", default=1500, help="Cap on node count.")
def graph(root: str, files: tuple[str, ...], max_nodes: int) -> None:
    root_p = Path(root).expanduser().resolve()
    store = GraphStore.get_instance(root_p / ".yanzhiti_code_graph.db")
    if not store.load_full().symbols:
        parse_project(store, root_p)
    report = None
    if files:
        report = analyze_impact(store, [str(root_p / f) for f in files],
                                root=root_p)
    click.echo(json.dumps(graph_json(store, report=report, max_nodes=max_nodes),
                          ensure_ascii=False))


@crg_group.command(name="jump", help="LSP definition → callers closed loop.")
@click.argument("root", type=click.Path(exists=True, file_okay=False))
@click.argument("file", type=click.Path())
@click.argument("line", type=int)
@click.argument("character", type=int)
@click.option("--hops", default=3, help="Caller hops to walk.")
def jump(root: str, file: str, line: int, character: int, hops: int) -> None:
    root_p = Path(root).expanduser().resolve()
    target = root_p / file
    result = lsp_jump(root_p, target, line, character, max_hops=hops)
    click.echo(json.dumps(result, ensure_ascii=False, indent=2))


# Register under the lazy subcommands map used by cli/main.py.
crg_cmd = crg_group
