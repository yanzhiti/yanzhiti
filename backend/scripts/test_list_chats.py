import httpx, sys, json
sys.stdout.reconfigure(encoding='utf-8')

# List all chats
r = httpx.get('http://127.0.0.1:8665/api/chats?limit=5', timeout=10)
chats = r.json()
for c in chats:
    cid = c.get('id', '')
    name = c.get('name', '')
    updated = c.get('updated_at', '')
    print(f'{cid} | {name} | {updated}')
