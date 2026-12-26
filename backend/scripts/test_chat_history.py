#!/usr/bin/env python3
"""Check chat history from backend."""
import sys
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

r = httpx.get('http://127.0.0.1:8665/api/chats/8c2a784a-321a-4c42-9d43-3dbf59d79d5c', timeout=10)
d = r.json()
msgs = d.get('messages', [])
print(f"status={r.status_code} msg_count={len(msgs)}")
for i, m in enumerate(msgs[:10]):
    role = m.get('role', '?')
    content = m.get('content', '')
    if isinstance(content, list):
        text = ' '.join(
            block.get('text', '')[:80]
            for block in content
            if isinstance(block, dict) and block.get('type') == 'text'
        )
    elif isinstance(content, str):
        text = content[:100]
    else:
        text = str(content)[:100]
    print(f"  [{i}] role={role} text={text}")
