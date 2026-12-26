# -*- coding: utf-8 -*-
import sys, time, json, httpx

sys.stdout.reconfigure(encoding="utf-8")
sid = "v1-" + str(int(time.time()))
body = {
    "input": [{"role": "user", "content": [{"type": "text", "text": "hi, reply in 5 words"}]}],
    "session_id": sid,
    "user_id": "v1",
    "channel": "console",
    "stream": True,
}
c = httpx.Client(timeout=httpx.Timeout(connect=10, read=300, write=10, pool=10))
with c.stream("POST", "http://127.0.0.1:8665/api/console/chat",
              headers={"Content-Type": "application/json", "X-Agent-Id": "default"}, json=body) as r:
    txt = []
    for line in r.iter_lines():
        if line.startswith("data:"):
            s = line[5:].strip()
            if s == "[DONE]":
                break
            try:
                d = json.loads(s)
            except Exception:
                continue
            for it in d.get("output", []):
                if it.get("type") == "text":
                    txt.append(it.get("text", ""))
                elif it.get("type") == "message":
                    for cc in it.get("content", []):
                        if cc.get("type") == "text":
                            txt.append(cc.get("text", ""))
    print("REPLY:", "".join(txt)[:150])
