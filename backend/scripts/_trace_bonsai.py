# -*- coding: utf-8 -*-
import sys, time, json, httpx

sys.stdout.reconfigure(encoding="utf-8")
sid = "trace-" + str(int(time.time()))
body = {
    "input": [{"role": "user", "content": [{"type": "text", "text": "你好，用一句话介绍你自己"}]}],
    "session_id": sid,
    "user_id": "trace",
    "channel": "console",
    "stream": True,
}
c = httpx.Client(timeout=httpx.Timeout(connect=10, read=400, write=10, pool=10))
with c.stream("POST", "http://127.0.0.1:8665/api/console/chat",
              headers={"Content-Type": "application/json", "X-Agent-Id": "default"}, json=body) as r:
    print("HTTP", r.status_code)
    n = 0
    for line in r.iter_lines():
        if not line.startswith("data:"):
            continue
        s = line[5:].strip()
        if s == "[DONE]":
            print("[DONE]")
            break
        try:
            d = json.loads(s)
        except Exception:
            print("RAW:", s[:120])
            continue
        n += 1
        st = d.get("status")
        out = d.get("output", [])
        err = d.get("error")
        if err:
            print(f"#{n} STATUS={st} ERROR={err}")
        elif out:
            # 打印 output 的结构摘要
            summary = []
            for it in out:
                t = it.get("type")
                if t == "text":
                    summary.append(("text", it.get("text", "")[:40]))
                elif t == "message":
                    cts = it.get("content", [])
                    txt = "".join(x.get("text", "") for x in cts if isinstance(x, dict))
                    summary.append(("msg", txt[:40]))
                else:
                    summary.append((t, str(it)[:40]))
            print(f"#{n} STATUS={st} OUT={summary}")
        else:
            print(f"#{n} STATUS={st} keys={list(d.keys())}")
