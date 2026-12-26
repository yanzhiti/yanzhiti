import json, sys
sys.stdout.reconfigure(encoding='utf-8')
f = open(r'C:\Users\LML\.yanzhiti\workspaces\default\sessions\console\default_1787562823976.json', 'r', encoding='utf-8')
data = json.load(f)
msgs = data['agent']['state']['context']
for i, m in enumerate(msgs):
    role = m.get('role', '?')
    name = m.get('name', '')
    texts = []
    for c in m.get('content', []):
        if c.get('type') == 'text':
            t = c.get('text', '')
            texts.append(t[:400] if len(t) > 400 else t)
    combined = '\n'.join(texts)
    label = f'{role}' if not name else f'{role}/{name}'
    print(f'=== [{i}] {label} ===')
    print(combined)
    print()