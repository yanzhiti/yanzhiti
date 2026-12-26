# -*- coding: utf-8 -*-
"""Encrypted bundled-resource loader (anti-tamper layer 2, resource side).

Sensitive plaintext resources (security scanner rules, agent SOUL/MEMORY
prompts) are AES-GCM encrypted at build time by
``scripts/pack-tauri/encrypt_resources.py`` into a single ``resources.enc``
blob + ``resources.manifest.json``. At runtime this module decrypts them
**in memory only** — the plaintext never touches disk.

The decryption key is supplied via the ``YZT_RES_KEY`` environment variable,
which the Tauri Rust shell injects at process start (see console/src-tauri).
Without it (e.g. a plain ``python -m`` dev run) the module transparently falls
back to reading the original plaintext files from disk, so development and the
source tree keep working unchanged.

Only the two most sensitive resource trees are encrypted:
  - src/yanzhiti/security/**/rules   (scanner signatures / policies)
  - src/yanzhiti/agents/md_files      (SOUL / MEMORY system prompts)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Dict

# Relative path (inside the bundle / source tree) of the encrypted blob + manifest.
_RESOURCES_BLOB = "resources.enc"
_RESOURCES_MANIFEST = "resources.manifest.json"

# In-memory cache of already-decrypted resources (rel_path -> plaintext bytes).
_CACHE: Dict[str, bytes] = {}

# Marker so importers can detect whether we are running from the encrypted bundle.
USING_ENCRYPTED_BUNDLE = False

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except Exception:  # cryptography not in dev env — fall back to plaintext files
    AESGCM = None  # type: ignore


def _resolve_bundle_paths() -> tuple[Path, Path] | None:
    """Locate the encrypted blob + manifest next to this module (in the bundle)."""
    here = Path(__file__).resolve().parent
    blob = here / _RESOURCES_BLOB
    manifest = here / _RESOURCES_MANIFEST
    if blob.exists() and manifest.exists():
        return blob, manifest
    return None


def _key() -> bytes | None:
    raw = os.environ.get("YZT_RES_KEY")
    if not raw:
        return None
    # Accept either a raw 32-byte key (base64) or a hex string.
    try:
        return base64.b64decode(raw)
    except Exception:
        try:
            return bytes.fromhex(raw)
        except Exception:
            return None


def _load_index() -> tuple[AESGCM, Dict[str, dict], bytes] | None:
    paths = _resolve_bundle_paths()
    if paths is None:
        return None
    key = _key()
    if key is None or AESGCM is None:
        return None
    blob_path, manifest_path = paths
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    blob = blob_path.read_bytes()
    return AESGCM(key), manifest["entries"], blob


_INDEX = _load_index()
if _INDEX is not None:
    USING_ENCRYPTED_BUNDLE = True


def load_resource(rel_path: str) -> bytes:
    """Return the plaintext bytes of a bundled resource given its bundle-relative path.

    ``rel_path`` uses forward-slash separators, e.g.
    ``security/skill_scanner/rules/signatures/social_engineering.yaml``.
    Falls back to the on-disk plaintext file when not running from an encrypted
    bundle (dev mode).
    """
    if rel_path in _CACHE:
        return _CACHE[rel_path]

    if _INDEX is not None:
        _aesgcm, entries, blob = _INDEX
        entry = entries.get(rel_path)
        if entry is None:
            raise FileNotFoundError(f"encrypted resource not in manifest: {rel_path}")
        # Each entry is stored as: nonce(12) || ciphertext+tag, concatenated by
        # offset/length recorded in the manifest.
        off = entry["offset"]
        length = entry["length"]
        chunk = blob[off : off + length]
        nonce = chunk[:12]
        ct = chunk[12:]
        plain = _aesgcm.decrypt(nonce, ct, rel_path.encode("utf-8"))
        _CACHE[rel_path] = plain
        return plain

    # Dev fallback: read from the source tree next to this package root.
    src_root = Path(__file__).resolve().parent.parent
    p = src_root / rel_path
    if not p.exists():
        raise FileNotFoundError(f"resource not found: {rel_path}")
    data = p.read_bytes()
    _CACHE[rel_path] = data
    return data


def load_resource_text(rel_path: str) -> str:
    return load_resource(rel_path).decode("utf-8")


def using_encrypted_bundle() -> bool:
    return USING_ENCRYPTED_BUNDLE
