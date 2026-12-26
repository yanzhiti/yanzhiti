#!/usr/bin/env python3
"""Simulate the frontend chat flow end-to-end.

Reproduces what console/src/pages/Chat/hooks/useChatFetch.ts does:
  1. GET /api/auth/status            (auth gate)
  2. GET /api/provider/active-models (model configured?)
  3. POST /api/console/chat           (streaming SSE, get_or_create_chat inside)

Hits the Vite dev server (8655) so the /api proxy -> backend (8665) is also
exercised, matching the real browser path.
"""
from __future__ import annotations

import json
import sys
import time
import uuid

import httpx

FRONTEND = "http://127.0.0.1:8655"
AGENT_ID = "default"
TEST_SESSION = f"sim-{uuid.uuid4().hex[:8]}"
USER_ID = "sim-tester"


def main() -> int:
    headers = {
        "Content-Type": "application/json",
        "X-Agent-Id": AGENT_ID,
    }
    timeout = httpx.Timeout(connect=5.0, read=120.0, write=30.0, pool=5.0)

    with httpx.Client(base_url=FRONTEND, timeout=timeout, headers=headers) as c:
        # 1. auth status
        r = c.get("/api/auth/status")
        print(f"[1] auth/status -> {r.status_code} {r.text.strip()}")
        r.raise_for_status()
        auth = r.json()
        assert auth["enabled"] is False, "auth unexpectedly enabled; need token"

        # 2. active models (frontend useChatFetch calls providerApi.getActiveModels)
        r = c.get("/api/models/active", params={"scope": "effective", "agent_id": AGENT_ID})
        print(f"[2] active-models -> {r.status_code}")
        r.raise_for_status()
        am = r.json()
        llm = (am.get("active_llm") or {})
        if not (llm.get("provider_id") and llm.get("model")):
            print("    !! no active LLM configured; frontend would show model prompt")
            print(f"    payload: {json.dumps(am, ensure_ascii=False)[:300]}")
            return 2
        print(f"    active_llm = {llm.get('provider_id')} / {llm.get('model')}")

        # 3. POST /api/console/chat — streaming SSE, mirrors useChatFetch body
        body = {
            "input": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": "你好，请用一句话介绍你自己。"}],
                }
            ],
            "session_id": TEST_SESSION,
            "user_id": USER_ID,
            "channel": "console",
            "stream": True,
        }
        print(f"[3] POST /api/console/chat  session={TEST_SESSION}")
        print(f"    body.input[0].content[0].text = {body['input'][0]['content'][0]['text']}")

        t0 = time.time()
        first_byte_at = None
        event_count = 0
        final_status = None
        saw_text = False
        collected_text = []

        with c.stream("POST", "/api/console/chat", json=body) as resp:
            print(f"    response status={resp.status_code} "
                  f"content-type={resp.headers.get('content-type')}")
            if resp.status_code != 200:
                print(f"    !! body: {resp.read().decode(errors='replace')[:500]}")
                return 3
            for line in resp.iter_lines():
                if not line:
                    continue
                if first_byte_at is None:
                    first_byte_at = time.time() - t0
                if line.startswith("data:"):
                    event_count += 1
                    payload = line[5:].strip()
                    if not payload or payload == "[DONE]":
                        continue
                    try:
                        evt = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    # Track completion + text deltas (agentscope envelope)
                    if evt.get("status") == "completed" or evt.get("object") == "response":
                        final_status = evt.get("status")
                    out = evt.get("output") or []
                    for msg in out:
                        for part in (msg.get("content") or []):
                            txt = part.get("text") if isinstance(part, dict) else None
                            if txt:
                                collected_text.append(txt)
                                saw_text = True

        elapsed = time.time() - t0
        print(f"[3] done: events={event_count} "
              f"first_byte={first_byte_at:.2f}s total={elapsed:.2f}s")
        print(f"    final_status={final_status} saw_text={saw_text}")
        reply = "".join(collected_text).strip()
        print(f"    reply_text({len(reply)} chars): "
              f"{reply[:200]}{'...' if len(reply) > 200 else ''}")

        # 4. verify the chat got persisted (list + delete)
        r = c.get("/api/chats", params={"user_id": USER_ID, "channel": "console"})
        print(f"[4] GET /api/chats -> {r.status_code}")
        chats = r.json() if r.status_code == 200 else []
        mine = [x for x in chats if x.get("session_id") == TEST_SESSION
                or x.get("id", "").endswith(TEST_SESSION)]
        print(f"    persisted chats matching session: {len(mine)}")
        if mine:
            cid = mine[0]["id"]
            rd = c.delete(f"/api/chats/{cid}")
            print(f"    cleanup DELETE /api/chats/{cid} -> {rd.status_code}")

    ok = saw_text and final_status in ("completed", None)
    print("\n=== RESULT ===")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
