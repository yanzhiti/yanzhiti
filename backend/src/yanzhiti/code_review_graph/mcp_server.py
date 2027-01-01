# -*- coding: utf-8 -*-
"""CodeReview Graphs MCP server.

Exposes the code-graph + blast-radius capability to any MCP client
(Claude / Codex / etc.) as a small set of tools.  Crucially, the tools
return *only the minimal context* needed for a review — changed symbols,
their blast radius, and compact snippets — which is what delivers the
~65x Token saving vs. scanning the whole repository.

Run standalone:
    python -m yanzhiti.code_review_graph.mcp_server --root /path/to/repo

Or mount inside the platform MCP config service (see app/mcp).
"""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
from typing import Optional

try:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP
except ImportError:  # pragma: no cover - mcp>=2 把 FastMCP 改名为 MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP

from .graph_store import GraphStore
from .impact import analyze_impact, snippet_for_symbol
from .parser import iter_source_files, parse_file, parse_project
from .lsp_refine import refine_with_lsp
from .lsp_refine import lsp_jump as _lsp_jump_impl
from .visualize import export_html, graph_json

_logger = logging.getLogger(__name__)

mcp = FastMCP("CodeReviewGraphs")


def _store_for(root: Path) -> GraphStore:
    db = root / ".yanzhiti_code_graph.db"
    return GraphStore.get_instance(db)


@mcp.tool()
def build_graph(root: str, files: Optional[list[str]] = None) -> str:
    """Build / incrementally update the code graph for a repository.

    Args:
        root: absolute path to the repository root.
        files: optional list of changed files (relative to root) to parse;
               if omitted, the whole project is parsed incrementally.

    Returns JSON with stats: {"parsed", "skipped", "symbols"}.
    Only files whose content hash changed are re-parsed.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    if files:
        targets = [(root_p / f) for f in files]
        stats = parse_project(store, root_p, only_files=targets)
    else:
        stats = parse_project(store, root_p)
    return json.dumps(stats, ensure_ascii=False)


@mcp.tool()
def analyze_impact_radius(root: str, changed_files: list[str]) -> str:
    """Compute the blast radius of a change set.

    Args:
        root: absolute path to the repository root.
        changed_files: files touched by the change (relative to root).

    Returns JSON: changed symbols, affected symbols/files (blast radius),
    test gaps, and a 0-100 risk score.  Only the graph is consulted — no
    source is shipped to the model, so this is Token-cheap.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    report = analyze_impact(store, [str(root_p / f) for f in changed_files],
                            root=root_p)
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2)


@mcp.tool()
def get_review_context(root: str, changed_files: list[str],
                       max_symbols: int = 40) -> str:
    """Return a compact, review-ready context for a change set.

    Args:
        root: absolute path to the repository root.
        changed_files: files touched by the change (relative to root).
        max_symbols: cap on affected symbols to inline as snippets
                     (default 40). Keeps the payload small.

    Returns JSON: the impact report plus compact code snippets for the
    top-N affected symbols.  This is the single payload an AI review tool
    should consume instead of scanning the repo.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    report = analyze_impact(store, [str(root_p / f) for f in changed_files],
                            root=root_p)
    snippets = []
    for sid in report.affected_symbols[:max_symbols]:
        snip = snippet_for_symbol(store, sid, root_p)
        if snip:
            snippets.append(snip)
    payload = report.to_dict()
    payload["snippets"] = snippets
    return json.dumps(payload, ensure_ascii=False, indent=2)


@mcp.tool()
def refine_with_language_server(root: str, changed_files: Optional[list[str]] = None) -> str:
    """Refine graph edges with a real language server (raises F1).

    Args:
        root: absolute path to the repository root.
        changed_files: optional subset of files to refine (others skipped).
            If omitted, the whole graph is refined. Requires an installed
            language server (pylsp/pyright for Python, tsserver for TS/JS).

    Returns JSON with the number of new semantic call edges added.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    symbol_ids = None
    if changed_files:
        # Restrict refinement to symbols in the changed files.
        symbol_ids = [s.id for f in changed_files
                      for s in store.symbols_in_file(str(root_p / f))]
    added = refine_with_lsp(store, root_p, symbol_ids=symbol_ids)
    return json.dumps({"refined_edges_added": added}, ensure_ascii=False)


@mcp.tool()
def export_graph_html(root: str, out_path: str,
                     changed_files: Optional[list[str]] = None) -> str:
    """Export an interactive D3.js graph HTML (blast radius highlighted).

    Args:
        root: absolute path to the repository root.
        out_path: where to write the ``.html`` file.
        changed_files: optional changed files; if given, the export focuses
            on the blast radius and highlights changed/affected nodes.

    Returns JSON with the written path and node/link counts.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    report = None
    if changed_files:
        report = analyze_impact(
            store, [str(root_p / f) for f in changed_files], root=root_p)
    out = Path(out_path).expanduser().resolve()
    export_html(store, out, report=report)
    g = store.load_full()
    return json.dumps({
        "path": str(out),
        "nodes": len(g.symbols),
        "links": len(g.edges),
    }, ensure_ascii=False)


@mcp.tool()
def get_graph_json(root: str, changed_files: Optional[list[str]] = None,
                  max_nodes: int = 1500) -> str:
    """Return the code graph as JSON (for a custom UI / REST consumer).

    Args:
        root: absolute path to the repository root.
        changed_files: optional changed files to focus the blast radius on.
        max_nodes: cap on nodes returned (default 1500).

    Returns JSON with ``nodes``, ``links`` and the (optional) ``report``
    containing the blast-radius highlight info.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    store = _store_for(root_p)
    if not store.load_full().symbols:
        parse_project(store, root_p)
    report = None
    if changed_files:
        report = analyze_impact(
            store, [str(root_p / f) for f in changed_files], root=root_p)
    return json.dumps(graph_json(store, report=report, max_nodes=max_nodes),
                      ensure_ascii=False)


@mcp.tool()
def lsp_jump(root: str, file: str, line: int, character: int,
             max_hops: int = 3) -> str:
    """Definition → callers closed loop for a symbol location.

    Args:
        root: absolute path to the repository root.
        file: file containing the symbol (relative to root).
        line: 1-based line of the symbol.
        character: 1-based column of the symbol.
        max_hops: how many caller-hops to walk (default 3).

    Returns JSON with ``definition`` (the symbol's defining location) and
    ``callers`` (every symbol that references it, up to ``max_hops`` away).
    Safe no-op if no language server is installed.
    """
    root_p = Path(root).expanduser().resolve()
    if not root_p.is_dir():
        return json.dumps({"error": f"not a directory: {root}"})
    target = root_p / file
    if not target.exists():
        return json.dumps({"error": f"file not found: {file}"})
    result = _lsp_jump_impl(root_p, target, line, character, max_hops=max_hops)
    return json.dumps(result, ensure_ascii=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeReview Graphs MCP server")
    parser.add_argument("--root", default=".", help="repository root to serve")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    _logger.info("Starting CodeReviewGraphs MCP server for %s", args.root)
    mcp.run()


if __name__ == "__main__":
    main()
