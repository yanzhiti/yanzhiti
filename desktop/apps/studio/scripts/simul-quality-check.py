"""翻译质量验证：运行每种音频一次，输出完整翻译结果。"""
import base64, json, os, subprocess, sys, time, threading

WORKER = os.path.join(os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py")
PYTHON = sys.executable
GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"

AUDIO_DIR = os.path.join(os.path.dirname(__file__), "test-audio")
TESTS = [
    ("zh-short.wav", "zh-en", "中文短句 1.7s"),
    ("test-zh.wav", "zh-en", "中文中句 6.8s"),
    ("zh-long.wav", "zh-en", "中文长句 17.0s"),
    ("en-short.wav", "en-zh", "英文短句 1.8s"),
    ("test-en.wav", "en-zh", "英文中句 7.6s"),
    ("en-long.wav", "en-zh", "英文长句 19.1s"),
]

env = os.environ.copy()
env["GGML_VULKAN_ALLOW_HOST"] = "1"
proc = subprocess.Popen(
    [PYTHON, "-u", WORKER],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    env=env, encoding="utf-8", errors="replace", bufsize=1,
)
threading.Thread(target=lambda: [sys.stderr.write(f"[stderr] {l}") for l in proc.stderr], daemon=True).start()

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

print("加载模型...")
send({"msg": "load", "gguf": GGUF, "audio_tower": AUDIO_TOWER, "config": CONFIG})
while True:
    msg = recv(timeout=180)
    if msg and msg.get("type") == "loaded":
        print(f"加载完成: {msg.get('seconds')}s\n")
        break
    if msg and msg.get("type") == "error":
        print(f"加载失败: {msg.get('message')}")
        sys.exit(1)

for i, (fname, direction, desc) in enumerate(TESTS):
    path = os.path.join(AUDIO_DIR, fname)
    with open(path, "rb") as f:
        wav_b64 = base64.b64encode(f.read()).decode()
    t0 = time.time()
    send({"msg": "translate", "id": i + 1, "wav_b64": wav_b64, "direction": direction})
    while True:
        msg = recv(timeout=120)
        if msg is None:
            print(f"  {desc}: 无响应")
            break
        t = msg.get("type")
        if t == "phase":
            continue
        if t == "result":
            elapsed = time.time() - t0
            timing = msg.get("timing", {})
            print(f"{'='*60}")
            print(f"  {desc} ({direction})")
            print(f"  耗时: {elapsed:.2f}s, n_gen={timing.get('n_gen',0)}")
            print(f"  源文: {msg.get('source','')}")
            print(f"  译文: {msg.get('target','')}")
            break
        if t == "error":
            print(f"  {desc}: ERROR: {msg.get('message')}")
            break

send({"msg": "quit"})
proc.wait(timeout=10)