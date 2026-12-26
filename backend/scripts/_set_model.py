# -*- coding: utf-8 -*-
import sys, urllib.request, json

body = {
    "scope": "agent",
    "agent_id": "default",
    "provider_id": "lmstudio",
    "model": sys.argv[1] if len(sys.argv) > 1 else "prism-ml/bonsai-27b",
}
url = "http://127.0.0.1:8665/api/models/active"
data = json.dumps(body).encode()
req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="PUT")
try:
    with urllib.request.urlopen(req, timeout=30) as r:
        print("OK", r.status, r.read().decode()[:300])
except urllib.error.HTTPError as e:
    print("HTTP", e.code, e.read().decode()[:300])
except Exception as e:
    print("FAIL", type(e).__name__, str(e)[:200])
