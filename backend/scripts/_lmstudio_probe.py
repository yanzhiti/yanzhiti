# -*- coding: utf-8 -*-
"""Quick probe: is LM Studio bonsai-27b alive?"""
import urllib.request, json, sys

model = "prism-ml/bonsai-27b"
url = "http://localhost:1234/v1/chat/completions"
body = json.dumps({
    "model": model,
    "messages": [{"role": "user", "content": "reply in 3 words: hello"}],
    "max_tokens": 200,
}).encode()
req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.loads(r.read().decode())
        content = d["choices"][0]["message"]["content"]
        print(f"OK model={model} response={content!r}")
except urllib.error.HTTPError as e:
    print(f"HTTP {e.code} {e.read().decode()[:200]}")
    sys.exit(1)
except Exception as e:
    print(f"FAIL {type(e).__name__} {e}")
    sys.exit(1)