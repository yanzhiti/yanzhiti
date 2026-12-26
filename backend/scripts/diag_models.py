#!/usr/bin/env python3
"""Diagnose provider config: which providers are actually configured."""
import json
import sys
import httpx

r = httpx.get("http://127.0.0.1:8665/api/models", timeout=10.0)
ps = r.json()
configured = []
for p in ps:
    cfg = p.get("config") or {}
    has_key = bool(cfg.get("api_key"))
    has_base = bool(cfg.get("base_url"))
    if has_key or has_base:
        models = [m.get("id") or m.get("name") for m in (p.get("models") or [])]
        configured.append(
            (p.get("id"), p.get("enabled"), has_key, cfg.get("base_url"), models[:5])
        )

print(f"total providers: {len(ps)}")
print(f"configured (has api_key or base_url): {len(configured)}")
for pid, enabled, has_key, base_url, models in configured:
    print(f"  - {pid}: enabled={enabled} has_key={has_key} base_url={base_url!r}")
    print(f"      models: {models}")
