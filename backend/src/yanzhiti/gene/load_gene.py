# -*- coding: utf-8 -*-
"""Dependency-free gene loader for delivered child applications.

This module is copied verbatim into each ``gene_package/``. It imports only the
standard library plus the sibling ``gene_runtime.py`` / ``schema.py`` (also
copied), so a child app can inherit its gene WITHOUT installing yanzhiti.

Host integration example
-------------------------
    import sys, os
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "gene_package"))
    from load_gene import init_runtime
    rt = init_runtime(enforce_constitution=True)
    rt.fire("on_success", "my_tool", True)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Sibling copied modules (same directory when delivered).
from gene_runtime import GeneRuntime, get_runtime, init_runtime as _rt_init  # noqa: F401
from schema import BusinessDNA, GeneManifest  # noqa: F401


def load_manifest(package_dir: str | None = None) -> GeneManifest:
    """Load ``gene.json`` from the gene_package directory."""
    base = Path(package_dir) if package_dir else Path(__file__).parent
    gene_json = base / "gene.json"
    if not gene_json.exists():
        raise FileNotFoundError(f"gene.json not found in {base}")
    data = json.loads(gene_json.read_text(encoding="utf-8"))
    return GeneManifest.from_dict(data)


def init_runtime(
    enforce_constitution: bool = True,
    package_dir: str | None = None,
    state_path: str | None = None,
) -> GeneRuntime:
    """Load the manifest and initialise the process-wide gene runtime."""
    manifest = load_manifest(package_dir)
    return _rt_init(
        manifest=manifest,
        enforce_constitution=enforce_constitution,
        state_path=state_path,
    )


__all__ = [
    "load_manifest",
    "init_runtime",
    "GeneRuntime",
    "get_runtime",
    "BusinessDNA",
    "GeneManifest",
]
