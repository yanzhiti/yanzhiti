# -*- coding: utf-8 -*-
"""轮询 RSI 状态直到本轮结束或超时。"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8665/api/rsi/status"
MAX_MINUTES = float(sys.argv[1]) if len(sys.argv) > 1 else 25.0
INTERVAL = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0

start = time.time()
deadline = start + MAX_MINUTES * 60
last_round = None
while time.time() < deadline:
    try:
        d = json.load(urllib.request.urlopen(BASE, timeout=8))
        rnd = d.get("current_round")
        phase = d.get("phase")
        running = d.get("running")
        if rnd != last_round:
            print(
                f"[{time.strftime('%H:%M:%S')}] round={rnd} phase={phase} running={running}",
                flush=True,
            )
            last_round = rnd
        if running is False and phase == "idle":
            print(f"[{time.strftime('%H:%M:%S')}] CYCLE DONE: round={rnd}", flush=True)
            break
    except Exception as e:
        print(f"[{time.strftime('%H:%M:%S')}] ERR {e}", flush=True)
        time.sleep(5)
        continue
    time.sleep(INTERVAL)
print("POLL EXIT", flush=True)

def clamp(value, lo, hi):
    return max(lo, min(value, hi))
