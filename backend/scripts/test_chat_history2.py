#!/usr/bin/env python3
"""Check chat history from backend for a specific chat."""
import sys
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

chat_id = "17653e18-194b-4fc1-bbc2-dd1d5d02a3ca"  # fix4 session
r = httpx.get(f'http://127.0.0.1:8665/api/chats/{chat_id}', timeout=10)
d = r.json()
msgs = d.get('messages', [])
print(f"Chat: {chat_id}")
print(f"status={r.status_code} msg_count={len(msgs)}")
for i, m in enumerate(msgs):
    role = m.get('role', '?')
    content = m.get('content', '')
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                t = block.get('type', '')
                if t == 'text':
                    parts.append(f"text:{block.get('text', '')[:80]}")
                elif t == 'thinking':
                    parts.append(f"thinking:{block.get('thinking', '')[:80]}")
                else:
                    parts.append(f"{t}:{str(block)[:60]}")
        text = ' | '.join(parts)
    elif isinstance(content, str):
        text = content[:100]
    else:
        text = str(content)[:100]
    print(f"  [{i}] role={role} text={text}")
