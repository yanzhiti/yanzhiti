#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Encrypt sensitive plaintext resources for the desktop bundle (anti-tamper P2).

Scans the two most sensitive resource trees and produces:
  - resources.enc            : concatenation of nonce||ciphertext for every file
  - resources.manifest.json  : { key, entries: { rel_path: {offset, length, sha256} } }

The key is taken from YZT_RES_KEY (base64 or hex, 32 bytes). The Tauri Rust
shell injects the same key at runtime via YZT_RES_KEY so the Python loader can
decrypt in memory (see src/yanzhiti/resources/loader.py).

Tree 1: src/yanzhiti/security/**/rules      (scanner signatures / policies)
Tree 2: src/yanzhiti/agents/md_files        (SOUL / MEMORY system prompts)

Run from the repo root, or it auto-detects the repo root from this file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SRC = REPO_ROOT / "src" / "yanzhiti"

# (source dir under SRC, bundle-relative prefix). Only the genuinely sensitive
# plaintext resources are encrypted — scanner signatures and agent SOUL/MEMORY
# prompts. Source .py files are handled by the Cython layer (cythonize_core.py),
# NOT here, so we never double-encrypt or pull in __pycache__/*.pyc.
TREES = [
    (SRC / "security" / "skill_scanner" / "rules" / "signatures",
     "security/skill_scanner/rules/signatures"),
    (SRC / "security" / "tool_guard" / "rules",
     "security/tool_guard/rules"),
    (SRC / "agents" / "md_files", "agents/md_files"),
]

# Only encrypt YAML / Markdown — never Python sources or caches.
_ALLOWED_SUFFIXES = {".yaml", ".yml", ".md"}


def _iter_files() -> list[Path]:
    out: list[Path] = []
    for base, _prefix in TREES:
        if not base.exists():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            if p.suffix.lower() not in _ALLOWED_SUFFIXES:
                continue
            if "__pycache__" in p.parts:
                continue
            out.append(p)
    return out


def main() -> int:
    raw = os.environ.get("YZT_RES_KEY")
    if not raw:
        print("ERROR: YZT_RES_KEY not set; cannot encrypt resources", file=sys.stderr)
        return 1
    try:
        key = base64.b64decode(raw)
    except Exception:
        try:
            key = bytes.fromhex(raw)
        except Exception:
            print("ERROR: YZT_RES_KEY must be base64 or hex 32-byte key", file=sys.stderr)
            return 1
    if len(key) != 32:
        print(f"ERROR: YZT_RES_KEY must be 32 bytes, got {len(key)}", file=sys.stderr)
        return 1

    files = _iter_files()
    if not files:
        print("no sensitive resources found to encrypt", file=sys.stderr)
        return 1

    aes = AESGCM(key)
    blob = bytearray()
    entries: dict[str, dict] = {}
    for f in files:
        # Determine bundle-relative path.
        rel = None
        for base, prefix in TREES:
            try:
                rel = prefix + "/" + str(f.relative_to(base).as_posix())
                break
            except ValueError:
                continue
        if rel is None:
            continue
        plaintext = f.read_bytes()
        nonce = os.urandom(12)
        ct = aes.encrypt(nonce, plaintext, rel.encode("utf-8"))
        offset = len(blob)
        blob += nonce + ct
        entries[rel] = {
            "offset": offset,
            "length": len(nonce) + len(ct),
            "sha256": hashlib.sha256(plaintext).hexdigest(),
        }
        print(f"  encrypted {rel} ({len(plaintext)} bytes)")

    out_dir = SRC / "resources"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "resources.enc").write_bytes(bytes(blob))
    (out_dir / "resources.manifest.json").write_text(
        json.dumps({"entries": entries}, indent=2, sort_keys=True), encoding="utf-8"
    )
    print(f"[encrypt_resources] {len(entries)} files -> {out_dir}/resources.enc")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
