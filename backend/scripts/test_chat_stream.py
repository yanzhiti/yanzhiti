#!/usr/bin/env python3
"""Test chat streaming via backend API."""
import sys
import time
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

sid = f"fix4-{int(time.time())}"
body = {
    "input": [{"role": "user", "content": [{"type": "text", "text": "Say hello in one sentence."}]}],
    "session_id": sid,
    "user_id": "test",
    "channel": "console",
    "stream": True,
}
print(f"Session: {sid}")
print("Sending request...")

client = httpx.Client(timeout=httpx.Timeout(connect=10, read=300, write=10, pool=10))
try:
    with client.stream(
        "POST",
        "http://127.0.0.1:8665/api/console/chat",
        headers={"Content-Type": "application/json", "X-Agent-Id": "default"},
        json=body,
    ) as r:
        print(f"status: {r.status_code}")
        for line in r.iter_lines():
            if line.startswith("data:"):
                # Try to parse and show key info
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    print("=== DONE ===")
                    break
                try:
                    data = json.loads(data_str)
                    status = data.get("status", "")
                    if status:
                        print(f"  status={status}")
                    output = data.get("output", [])
                    for item in output:
                        t = item.get("type", "")
                        if t == "message":
                            content = item.get("content", [])
                            for c in content:
                                ct = c.get("type", "")
                                if ct == "text":
                                    print(f"  TEXT: {c.get('text', '')[:200]}")
                                elif ct == "thinking":
                                    print(f"  THINKING: {c.get('thinking', '')[:100]}")
                        elif t == "text":
                            print(f"  TEXT_DELTA: {item.get('text', '')[:200]}")
                        elif t == "thinking":
                            print(f"  THINKING_DELTA: {item.get('thinking', '')[:100]}")
                        elif t == "tool_call":
                            print(f"  TOOL_CALL: {item.get('name', '')}")
                        elif t == "tool_result":
                            print(f"  TOOL_RESULT: {str(item.get('output', ''))[:100]}")
                    error = data.get("error")
                    if error:
                        print(f"  ERROR: {json.dumps(error, ensure_ascii=False)[:300]}")
                except json.JSONDecodeError:
                    print(f"  RAW: {data_str[:200]}")
except Exception as e:
    print(f"Exception: {e}")
