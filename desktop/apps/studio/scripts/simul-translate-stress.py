"""连续调用 translate_audio 16 次，验证是否崩溃。"""
import base64, io, json, os, subprocess, sys, time, wave, threading

import numpy as np

WORKER = os.path.join(os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py")
PYTHON = sys.executable
GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"

def main():
    test_wav = os.path.join(os.path.dirname(__file__), "test-audio", "test-zh.wav")
    with open(test_wav, "rb") as f:
        wav = f.read()
    wav_b64 = base64.b64encode(wav).decode()

    env = os.environ.copy()
    env["GGML_VULKAN_ALLOW_HOST"] = "1"
    proc = subprocess.Popen(
        [PYTHON, "-u", WORKER],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env, encoding="utf-8", errors="replace", bufsize=1,
    )
    def send(obj):
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()
    def recv(timeout=120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    return None
                continue
            return json.loads(line.strip())
        return None
    threading.Thread(target=lambda: [sys.stderr.write(f"[stderr] {l}") for l in proc.stderr], daemon=False).start()

    print("加载模型...")
    send({"msg": "load", "gguf": GGUF, "audio_tower": AUDIO_TOWER, "config": CONFIG})
    while True:
        msg = recv(timeout=180)
        if msg and msg.get("type") == "loaded":
            print(f"加载完成: {msg.get('seconds')}s\n")
            break
        if msg and msg.get("type") == "error":
            print(f"加载失败: {msg.get('message')}")
            return

    N = 50
    print(f"连续 {N} 次 translate_audio (zh→en)...")
    for i in range(N):
        t0 = time.time()
        send({"msg": "translate", "id": i + 1, "wav_b64": wav_b64, "direction": "zh-en"})
        while True:
            msg = recv(timeout=120)
            if msg is None:
                print(f"  #{i+1}: 无响应")
                break
            if msg.get("type") == "phase":
                print(f"  [phase] {msg.get('phase')}: {msg.get('message','')}")
                continue
            if msg.get("type") == "result":
                elapsed = time.time() - t0
                timing = msg.get("timing", {})
                print(f"  #{i+1}: {elapsed:.2f}s target={msg.get('target','')[:40]} "
                      f"pp={timing.get('pp',0):.3f} tg={timing.get('tg',0):.3f} "
                      f"n_gen={timing.get('n_gen',0)}")
                break
            if msg.get("type") == "error":
                print(f"  #{i+1}: ERROR: {msg.get('message')}")
                break
            if msg.get("type") == "partial":
                pass

    print(f"\n完成 {N} 次 translate_audio")
    send({"msg": "quit"})
    proc.wait(timeout=10)

if __name__ == "__main__":
    main()