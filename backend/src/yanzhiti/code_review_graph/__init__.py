# -*- coding: utf-8 -*-
"""CodeReview Graphs — precise, Token-efficient AI code review.

Public API for the code-review-graph capability.  Builds a code graph
(functions / classes / call + import edges) backed by local-first SQLite,
then offers blast-radius ("explosion radius") impact analysis so an AI
reviewer only ever sees the symbols actually affected by a change.
"""

from __future__ import annotations

from .graph_store import CodeGraph, Edge, GraphStore, Symbol
from .impact import ImpactReport, analyze_impact
from .parser import iter_source_files, parse_file, parse_project
from .lsp_refine import refine_with_lsp
from .visualize import export_html, graph_json

__all__ = [
    "CodeGraph",
    "Edge",
    "GraphStore",
    "ImpactReport",
    "Symbol",
    "analyze_impact",
    "export_html",
    "graph_json",
    "iter_source_files",
    "parse_file",
    "parse_project",
    "refine_with_lsp",
]
