# -*- coding: utf-8 -*-
"""Incubation & delivery of a self-contained gene package.

``incubate`` turns a :class:`BusinessDNA` (or a domain preset) into a child
application's ``gene_package/`` directory containing:
  * ``gene.json``      — the manifest (whitepaper embedded as constitution)
  * ``load_gene.py``   — dependency-free loader/runtime re-export
  * ``gene_runtime.py``— the lightweight engine (copied from runtime.py)
  * ``__init__.py``    — package marker
  * ``WHITEPAPER.md``  — human-curated constitution

The delivered package needs only the Python stdlib to run.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any

from .presets import build_preset
from .runtime import GeneRuntime
from .schema import BusinessDNA, GeneManifest


def incubate(
    child: str,
    domain: str = "generic",
    out: str | None = None,
    dna: BusinessDNA | None = None,
    enforce_constitution: bool = True,
) -> GeneManifest:
    """Create a GeneManifest for ``child`` from a domain preset or explicit DNA."""
    if dna is None:
        dna = build_preset(domain, child)
    manifest = GeneManifest(child=child, domain=dna.domain, gene=dna)
    return manifest


def deliver(manifest: GeneManifest, out: str) -> Path:
    """Write the self-contained gene_package into ``out`` and return its path."""
    out_path = Path(out) / "gene_package"
    out_path.mkdir(parents=True, exist_ok=True)

    # gene.json
    (out_path / "gene.json").write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # WHITEPAPER.md
    (out_path / "WHITEPAPER.md").write_text(
        f"# {manifest.child} 数字宪法（{manifest.domain}）\n\n"
        f"{manifest.gene.whitepaper}\n",
        encoding="utf-8",
    )

    # Copy the dependency-free engine + loader from this package.
    here = Path(__file__).parent
    shutil.copyfile(here / "schema.py", out_path / "schema.py")
    shutil.copyfile(here / "load_gene.py", out_path / "load_gene.py")
    # The engine is copied and its package-relative imports rewritten to
    # sibling (flat) imports so the delivered package needs no parent package.
    rt_src = (here / "runtime.py").read_text(encoding="utf-8")
    rt_src = rt_src.replace("from .schema import", "from schema import")
    (out_path / "gene_runtime.py").write_text(rt_src, encoding="utf-8")
    (out_path / "__init__.py").write_text("", encoding="utf-8")

    return out_path


def incubate_and_deliver(
    child: str,
    domain: str = "generic",
    out: str = ".",
    dna: BusinessDNA | None = None,
    enforce_constitution: bool = True,
) -> dict[str, Any]:
    """One-shot: build preset, deliver package, return a summary dict."""
    t0 = time.time()
    manifest = incubate(
        child=child, domain=domain, dna=dna,
        enforce_constitution=enforce_constitution,
    )
    pkg_dir = deliver(manifest, out)
    return {
        "child": child,
        "domain": manifest.domain,
        "gene_id": manifest.gene_id,
        "package_dir": str(pkg_dir),
        "rules": len(manifest.gene.rules),
        "entities": len(manifest.gene.entities),
        "elapsed_sec": round(time.time() - t0, 3),
    }
