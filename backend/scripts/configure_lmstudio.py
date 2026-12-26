#!/usr/bin/env python3
"""Configure LM Studio as the default agent's active LLM, then verify."""
import json
import sys
import httpx

BASE = "http://127.0.0.1:8665"
PROVIDER_ID = "lmstudio"
BASE_URL = "http://127.0.0.1:1234/v1"
API_KEY = "lm-studio"  # LM Studio ignores the key but the field is non-empty
MODEL = "microsoft/phi-4-mini-reasoning"
AGENT_ID = "default"

with httpx.Client(base_url=BASE, timeout=20.0) as c:
    # 1. configure provider
    r = c.put(
        f"/api/models/{PROVIDER_ID}/config",
        json={
            "api_key": API_KEY,
            "base_url": BASE_URL,
        },
    )
    print(f"[1] PUT /api/models/{PROVIDER_ID}/config -> {r.status_code}")
    if r.status_code != 200:
        print(r.text[:500])
        sys.exit(1)

    # 2. set as active model for default agent
    r = c.put(
        "/api/models/active",
        json={
            "provider_id": PROVIDER_ID,
            "model": MODEL,
            "scope": "agent",
            "agent_id": AGENT_ID,
        },
    )
    print(f"[2] PUT /api/models/active (agent={AGENT_ID}) -> {r.status_code}")
    if r.status_code != 200:
        print(r.text[:500])
        sys.exit(1)
    print("    " + json.dumps(r.json(), ensure_ascii=False))

    # 3. verify effective active model
    r = c.get(
        "/api/models/active",
        params={"scope": "effective", "agent_id": AGENT_ID},
    )
    print(f"[3] GET active (effective) -> {r.status_code} {r.json()}")
