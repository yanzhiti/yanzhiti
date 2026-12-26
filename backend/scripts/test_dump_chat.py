#!/usr/bin/env python3
"""Dump full chat history to inspect message content."""
import sys
import json
import httpx

sys.stdout.reconfigure(encoding='utf-8')

# Check the first chat (测试)
chat_id = "8c2a784a-321a-4c42-9d43-3dbf59d79d5c"
r = httpx.get(f'http://127.0.0.1:8665/api/chats/{chat_id}', timeout=10)
d = r.json()
msgs = d.get('messages', [])
print(f"Chat: {chat_id}")
print(f"status={r.status_code} msg_count={len(msgs)}")
print()
for i, m in enumerate(msgs):
    print(f"=== Message [{i}] ===")
    print(f"  role: {m.get('role')}")
    print(f"  id: {m.get('id')}")
    print(f"  type: {m.get('type')}")
    content = m.get('content', '')
    if isinstance(content, list):
        for j, block in enumerate(content):
            if isinstance(block, dict):
                bt = block.get('type', '')
                if bt == 'text':
                    print(f"  content[{j}] type=text text={block.get('text','')[:200]}")
                elif bt == 'thinking':
                    print(f"  content[{j}] type=thinking thinking={block.get('thinking','')[:200]}")
                else:
                    print(f"  content[{j}] type={bt} raw={str(block)[:200]}")
    elif isinstance(content, str):
        print(f"  content(string): {content[:200]}")
    else:
        print(f"  content: {str(content)[:200]}")
    meta = m.get('metadata', {})
    if meta:
        print(f"  metadata: {json.dumps(meta, ensure_ascii=False)[:200]}")
    print()

# Also check the raw session file
import os
session_path = os.path.expanduser(
    r"~\.yanzhiti\workspaces\default\sessions\console\1787025254179.json"
)
if os.path.exists(session_path):
    print(f"\n=== Raw session file: {session_path} ===")
    with open(session_path, 'r', encoding='utf-8') as f:
        raw = json.load(f)
    agent_state = raw.get('agent', {}).get('state', {})
    context = agent_state.get('context', [])
    print(f"Raw context msg count: {len(context)}")
    for i, m in enumerate(context):
        role = m.get('role', '?')
        content = m.get('content', [])
        if isinstance(content, list):
            texts = [b.get('text', '')[:80] for b in content if isinstance(b, dict) and b.get('type') == 'text']
            thinkings = [b.get('thinking', '')[:80] for b in content if isinstance(b, dict) and b.get('type') == 'thinking']
            print(f"  [{i}] role={role} texts={texts} thinkings={thinkings}")
        else:
            print(f"  [{i}] role={role} content={str(content)[:100]}")
else:
    print(f"\nSession file not found: {session_path}")
    # Try to find it
    sessions_dir = os.path.expanduser(r"~\.yanzhiti\workspaces\default\sessions\console")
    if os.path.exists(sessions_dir):
        files = os.listdir(sessions_dir)
        print(f"Available session files: {files[:10]}")
