import httpx, sys, json
sys.stdout.reconfigure(encoding='utf-8')

r = httpx.get('http://127.0.0.1:8665/api/chats/8c2a784a-321a-4c42-9d43-3dbf59d79d5c', timeout=10)
d = r.json()
msgs = d['messages']
for i, m in enumerate(msgs):
    role = m.get('role')
    mtype = m.get('type')
    content = m.get('content')
    content_str = json.dumps(content, ensure_ascii=False)[:300] if content else 'None'
    meta = m.get('metadata', {})
    inner = meta.get('metadata', {}) if isinstance(meta, dict) else {}
    tag = inner.get('yanzhiti_tag', '') if isinstance(inner, dict) else ''
    print(f'[{i}] role={role} type={mtype} tag={tag} content={content_str}')
print(f'\nTotal: {len(msgs)} messages')
