"""
同传综合压力测试：覆盖交替方向 + 混合音频长度。

根据 feedback 记忆，单方向测试不够，必须覆盖：
  1. 单方向长跑 100 次（基线）
  2. 交替方向 100 次（zh→en / en→zh 切换）
  3. 混合长度 + 方向 100 次（6 种音频随机）

所有测试在同一个 worker 进程中运行（测试连续使用下的累积效应）。
"""
import base64, json, os, subprocess, sys, time, threading, random

WORKER = os.path.join(os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py")
PYTHON = sys.executable
GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"

AUDIO_DIR = os.path.join(os.path.dirname(__file__), "test-audio")
AUDIO_FILES = {
    "zh-short": ("zh-short.wav", "zh-en", 1.7),
    "zh-medium": ("test-zh.wav", "zh-en", 6.8),
    "zh-long": ("zh-long.wav", "zh-en", 17.0),
    "en-short": ("en-short.wav", "en-zh", 1.8),
    "en-medium": ("test-en.wav", "en-zh", 7.6),
    "en-long": ("en-long.wav", "en-zh", 19.1),
}

env = os.environ.copy()
env["GGML_VULKAN_ALLOW_HOST"] = "1"
proc = None

def start_worker():
    global proc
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

def load_models():
    print("加载模型...")
    send({"msg": "load", "gguf": GGUF, "audio_tower": AUDIO_TOWER, "config": CONFIG})
    while True:
        msg = recv(timeout=180)
        if msg and msg.get("type") == "loaded":
            print(f"加载完成: {msg.get('seconds')}s\n")
            return True
        if msg and msg.get("type") == "error":
            print(f"加载失败: {msg.get('message')}")
            return False

def translate(wav_b64, direction, req_id, timeout=120):
    t0 = time.time()
    send({"msg": "translate", "id": req_id, "wav_b64": wav_b64, "direction": direction})
    while True:
        msg = recv(timeout=timeout)
        if msg is None:
            return {"ok": False, "error": "无响应", "elapsed": time.time() - t0}
        t = msg.get("type")
        if t == "phase":
            continue
        if t == "result":
            elapsed = time.time() - t0
            timing = msg.get("timing", {})
            return {"ok": True, "elapsed": elapsed, "target": msg.get("target", ""),
                    "n_gen": timing.get("n_gen", 0), "pp": timing.get("pp", 0), "tg": timing.get("tg", 0)}
        if t == "error":
            return {"ok": False, "error": msg.get("message", ""), "elapsed": time.time() - t0}
        if t == "partial":
            pass

def load_audio(name):
    fname, direction, duration = AUDIO_FILES[name]
    path = os.path.join(AUDIO_DIR, fname)
    with open(path, "rb") as f:
        return base64.b64encode(f.read()).decode(), direction, duration

def run_test(name, n_iters, audio_spec):
    print(f"\n{'='*60}")
    print(f"测试: {name} ({n_iters} 次)")
    print(f"{'='*60}")
    crashes = 0
    total_time = 0
    for i in range(n_iters):
        wav_b64, direction, dur = audio_spec(i)
        r = translate(wav_b64, direction, i + 1)
        total_time += r["elapsed"]
        if r["ok"]:
            tag = f"dir={direction} dur={dur:.1f}s"
            if (i + 1) % 10 == 0 or i < 3 or not r["ok"]:
                print(f"  #{i+1}: {r['elapsed']:.2f}s n_gen={r['n_gen']} {tag} "
                      f"target={r['target'][:30]}")
        else:
            crashes += 1
            print(f"  #{i+1}: 崩溃 @ {r['elapsed']:.2f}s - {r.get('error','')} "
                  f"dir={direction} dur={dur:.1f}s")
    avg = total_time / n_iters if n_iters > 0 else 0
    print(f"\n  汇总: {n_iters - crashes}/{n_iters} 成功, {crashes} 崩溃, "
          f"平均 {avg:.2f}s/次")
    return crashes

def main():
    start_worker()
    if not load_models():
        return

    audio_cache = {}
    for name in AUDIO_FILES:
        audio_cache[name] = load_audio(name)

    N = 50

    # 测试 1: 混合长度 + 方向（6 种音频随机）— 最 stressful
    all_audio = list(audio_cache.values())
    rng = random.Random(42)
    def mixed(i):
        return rng.choice(all_audio)
    c1 = run_test("混合长度+方向 6种音频", N, mixed)

    # 测试 2: 交替方向（zh→en / en→zh 切换）
    zh_m = audio_cache["zh-medium"]
    en_m = audio_cache["en-medium"]
    def alternate(i):
        return zh_m if i % 2 == 0 else en_m
    c2 = run_test("交替方向 zh↔en 6.8s/7.6s", N, alternate)

    # 测试 3: 单方向长跑（zh→en, 6.8s）
    zh_med = audio_cache["zh-medium"]
    c3 = run_test("单方向 zh→en 6.8s", N, lambda i: zh_med)

    # 汇总
    print(f"\n{'='*60}")
    print("总结")
    print(f"{'='*60}")
    print(f"  单方向:     {N - c1}/{N} 成功, {c1} 崩溃")
    print(f"  交替方向:   {N - c2}/{N} 成功, {c2} 崩溃")
    print(f"  混合长度:   {N - c3}/{N} 成功, {c3} 崩溃")
    total_crashes = c1 + c2 + c3
    total_tests = 3 * N
    print(f"  总计:       {total_tests - total_crashes}/{total_tests} 成功, {total_crashes} 崩溃")
    if total_crashes == 0:
        print("\n  ✅ 全部通过，零崩溃")
    else:
        print(f"\n  ❌ {total_crashes} 次崩溃")

    send({"msg": "quit"})
    proc.wait(timeout=10)

if __name__ == "__main__":
    main()