#!/usr/bin/env python3
"""Verify chat history API returns correct data for frontend rendering."""
import sys
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

# Check the "测试" chat
chat_id = "8c2a784a-321a-4c42-9d43-3dbf59d79d5c"
r = httpx.get(f'http://127.0.0.1:8665/api/chats/{chat_id}', timeout=10)
d = r.json()
msgs = d.get('messages', [])
print(f"Chat: {chat_id}")
print(f"status={r.status_code} msg_count={len(msgs)}")
print()

# Simulate what the frontend convertMessages does
from enum import Enum

ROLE_USER = "user"

for i, m in enumerate(msgs):
    role = m.get('role', '?')
    mtype = m.get('type', 'message')
    content = m.get('content', '')
    
    if isinstance(content, list):
        texts = []
        for block in content:
            if isinstance(block, dict):
                bt = block.get('type', '')
                if bt == 'text':
                    texts.append(block.get('text', '')[:80])
        text_preview = ' | '.join(texts)
    elif isinstance(content, str):
        text_preview = content[:80]
    else:
        text_preview = str(content)[:80]
    
    # Simulate frontend logic
    if role == ROLE_USER:
        action = "buildUserCard → AgentScopeRuntimeRequestCard"
    elif mtype == "reasoning":
        action = "SKIP (reasoning/thinking - not displayed)"
    else:
        action = "buildResponseCard → ResponseCard"
    
    print(f"  [{i}] role={role} type={mtype} action={action}")
    print(f"       text={text_preview}")
    print()

# Summary
user_msgs = [m for m in msgs if m.get('role') == 'user']
reasoning_msgs = [m for m in msgs if m.get('type') == 'reasoning']
assistant_msgs = [m for m in msgs if m.get('role') == 'assistant' and m.get('type') != 'reasoning']

print(f"Summary:")
print(f"  User messages (visible): {len(user_msgs)}")
print(f"  Reasoning messages (skipped): {len(reasoning_msgs)}")
print(f"  Assistant messages (visible): {len(assistant_msgs)}")
print()
if user_msgs and assistant_msgs:
    print("✅ Frontend will show user message + assistant reply correctly")
else:
    print("❌ Missing user or assistant messages!")
