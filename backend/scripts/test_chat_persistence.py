#!/usr/bin/env python3
"""Test chat flow: send message, check persistence, reload history."""
import sys
import time
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

sid = f"persist-test-{int(time.time())}"
body = {
    "input": [{"role": "user", "content": [{"type": "text", "text": "你好，请用一句话介绍你自己。"}]}],
    "session_id": sid,
    "user_id": "test",
    "channel": "console",
    "stream": True,
}
print(f"=== Session: {sid} ===")
print("Step 1: Sending message...")

client = httpx.Client(timeout=httpx.Timeout(connect=10, read=300, write=10, pool=10))

# Step 1: Send message and consume SSE stream
assistant_text = ""
chat_id = None
try:
    with client.stream(
        "POST",
        "http://127.0.0.1:8665/api/console/chat",
        headers={"Content-Type": "application/json", "X-Agent-Id": "default"},
        json=body,
    ) as r:
        print(f"  status: {r.status_code}")
        for line in r.iter_lines():
            if line.startswith("data:"):
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    print("  === STREAM DONE ===")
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
                                    txt = c.get("text", "")
                                    assistant_text += txt
                                    print(f"  TEXT: {txt[:200]}")
                    error = data.get("error")
                    if error:
                        print(f"  ERROR: {json.dumps(error, ensure_ascii=False)[:300]}")
                except json.JSONDecodeError:
                    pass
except Exception as e:
    print(f"  Stream exception: {e}")

print(f"\nAssistant text: {assistant_text[:200]}")

# Step 2: Wait a moment, then check if the chat is in the list
print("\nStep 2: Checking chat list...")
time.sleep(2)
r = client.get("http://127.0.0.1:8665/api/chats", timeout=10)
chats = r.json()
our_chats = [c for c in chats if "persist-test" in c.get("session_id", "")]
if our_chats:
    chat_id = our_chats[0]["id"]
    print(f"  Found chat: id={chat_id} name={our_chats[0].get('name','')}")
else:
    print("  Chat NOT found in list!")
    
# Step 3: Fetch chat history (simulating page refresh)
if chat_id:
    print(f"\nStep 3: Fetching chat history (simulating page refresh)...")
    r = client.get(f"http://127.0.0.1:8665/api/chats/{chat_id}", timeout=10)
    d = r.json()
    msgs = d.get("messages", [])
    print(f"  status={r.status_code} msg_count={len(msgs)}")
    for i, m in enumerate(msgs):
        role = m.get("role", "?")
        content = m.get("content", "")
        if isinstance(content, list):
            text = " ".join(
                block.get("text", "")[:80]
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
        elif isinstance(content, str):
            text = content[:100]
        else:
            text = str(content)[:100]
        print(f"  [{i}] role={role} text={text}")
    
    if len(msgs) >= 2:
        has_user = any(m.get("role") == "user" and "你好" in str(m.get("content", "")) for m in msgs)
        has_assistant = any(m.get("role") == "assistant" for m in msgs)
        print(f"\n  User message preserved: {has_user}")
        print(f"  Assistant message preserved: {has_assistant}")
        if has_user and has_assistant:
            print("\n=== SUCCESS: Messages persisted correctly! ===")
        else:
            print("\n=== FAILURE: Messages lost after refresh! ===")
    else:
        print(f"\n=== FAILURE: Only {len(msgs)} messages found, expected >= 2 ===")
else:
    print("\n=== FAILURE: Chat not found, cannot test persistence ===")

client.close()
