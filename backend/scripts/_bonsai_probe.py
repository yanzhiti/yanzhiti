# -*- coding: utf-8 -*-
import urllib.request, json

model = "prism-ml/bonsai-27b"
url = "http://localhost:1234/v1/chat/completions"
body = json.dumps({
    "model": model,
    "messages": [{"role": "user", "content": "reply in 3 words: hello"}],
    "max_tokens": 30,
}).encode()
req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=90) as r:
        d = json.loads(r.read().decode())
        print("OK", d["choices"][0]["message"]["content"][:80])
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read().decode()[:200])
except Exception as e:
    print("FAIL", type(e).__name__, str(e)[:200])
