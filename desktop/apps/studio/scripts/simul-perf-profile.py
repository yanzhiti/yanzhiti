"""
同传 worker 性能剖析脚本。
生成测试音频 → 启动 worker → 测各阶段耗时 → 输出报告。
"""
import base64, io, json, os, subprocess, sys, time, wave

import numpy as np

def get_ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None

FFMPEG = get_ffmpeg()

async def make_real_speech(text: str, lang: str = "zh-CN") -> bytes:
    """用 edge-tts 生成语音，ffmpeg 转成 16kHz mono WAV。"""
    import edge_tts, tempfile, asyncio
    mp3_path = tempfile.mktemp(suffix=".mp3")
    wav_path = tempfile.mktemp(suffix=".wav")
    voice = "zh-CN-XiaoxiaoNeural" if lang.startswith("zh") else "en-US-AriaNeural"
    comm = edge_tts.Communicate(text, voice)
    await comm.save(mp3_path)
    if FFMPEG:
        subprocess.run([FFMPEG, "-y", "-i", mp3_path, "-ar", "16000",
                        "-ac", "1", "-f", "wav", wav_path],
                       capture_output=True)
        with open(wav_path, "rb") as f:
            data = f.read()
        os.unlink(mp3_path)
        os.unlink(wav_path)
        return data
    raise RuntimeError("ffmpeg not available")

WORKER = os.path.join(os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py")
PYTHON = sys.executable

GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"

def make_wav(seconds: float, sr: int = 16000) -> bytes:
    n = int(seconds * sr)
    t = np.arange(n) / sr
    sig = 0.3 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 440 * t)
    sig = (sig * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(sig.tobytes())
    return buf.getvalue()

def main():
    durations = [3.0, 6.8, 10.0, 15.0]
    print(f"=== 同传性能剖析 ===")
    print(f"音频时长: {durations}s, 采样率: 16kHz")
    print(f"启动 worker: {PYTHON} {WORKER}")
    print()

    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.dirname(WORKER) + os.pathsep + env.get("PYTHONPATH", "")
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

    stderr_lines = []
    import threading
    def drain_stderr():
        for line in proc.stderr:
            stderr_lines.append(line.rstrip())
    t = threading.Thread(target=drain_stderr, daemon=True)
    t.start()

    print("加载模型...")
    send({"msg": "load", "gguf": GGUF, "audio_tower": AUDIO_TOWER, "config": CONFIG})
    while True:
        msg = recv(timeout=180)
        if msg is None:
            print("ERROR: worker 无响应")
            for l in stderr_lines[-20:]:
                print(f"  stderr: {l}")
            return
        if msg.get("type") == "loaded":
            print(f"模型加载完成: {msg.get('seconds')}s\n")
            break
        if msg.get("type") == "error":
            print(f"加载失败: {msg.get('message')}")
            return
        if msg.get("type") == "phase":
            print(f"  phase: {msg.get('phase')} - {msg.get('message', '')}")

    results = []
    for dur in durations:
        wav = make_wav(dur)
        wav_b64 = base64.b64encode(wav).decode()

        print(f"--- 翻译 {dur}s 音频 (zh→en) ---")
        t_start = time.time()
        send({"msg": "translate", "id": 1, "wav_b64": wav_b64, "direction": "zh-en"})

        while True:
            msg = recv(timeout=60)
            if msg is None:
                print("  ERROR: 无响应")
                break
            if msg.get("type") == "partial":
                print(f"  partial: {msg.get('text', '')[:60]}")
            elif msg.get("type") == "result":
                timing = msg.get("timing", {})
                rtf = timing.get("total", 0) / dur if dur > 0 else 0
                print(f"  result: {msg.get('target', '')[:60]}")
                print(f"  耗时: {msg.get('seconds')}s, RTF={rtf:.2f}")
                if timing:
                    print(f"  分阶段: wav={timing['wav']}s tower={timing['tower']}s "
                          f"tok={timing['tok']}s embd={timing['embd']}s "
                          f"pp={timing['pp']}s tg={timing['tg']}s split={timing['split']}s")
                    print(f"  token: n_speech={timing.get('n_speech')} "
                          f"n_prompt={timing.get('n_prompt')} n_gen={timing.get('n_gen')}")
                results.append({"dur": dur, "rtf": rtf, **timing})
                break
            elif msg.get("type") == "error":
                print(f"  ERROR: {msg.get('message')}")
                break
        print()

    print("=== 正弦波汇总 ===")
    print(f"{'时长':>6} | {'RTF':>6} | {'tower':>6} | {'pp':>6} | {'tg':>6} | {'total':>6} | {'n_gen':>5}")
    print("-" * 65)
    for r in results:
        print(f"{r['dur']:>5.1f}s | {r['rtf']:>6.2f} | {r.get('tower',0):>6.3f} | "
              f"{r.get('pp',0):>6.3f} | {r.get('tg',0):>6.3f} | {r.get('total',0):>6.3f} | "
              f"{r.get('n_gen',0):>5}")

    print("\n=== 真实语音测试 ===")
    test_dir = os.path.join(os.path.dirname(__file__), "test-audio")
    test_texts = [
        ("test-zh.wav", "zh-en"),
        ("test-en.wav", "en-zh"),
    ]
    real_results = []
    for wav_name, direction in test_texts:
        wav_path = os.path.join(test_dir, wav_name)
        if not os.path.exists(wav_path):
            print(f"  跳过 {wav_name}: 文件不存在")
            continue
        with open(wav_path, "rb") as f:
            wav = f.read()
        with wave.open(io.BytesIO(wav), "rb") as wf:
            dur = wf.getnframes() / wf.getframerate()
        wav_b64 = base64.b64encode(wav).decode()
        print(f"\n--- 翻译 {wav_name} ({dur:.1f}s) {direction} ---")

        send({"msg": "translate", "id": 2, "wav_b64": wav_b64, "direction": direction})
        while True:
            msg = recv(timeout=60)
            if msg is None:
                print("  ERROR: 无响应")
                break
            if msg.get("type") == "partial":
                print(f"  partial: {msg.get('text', '')[:80]}")
            elif msg.get("type") == "result":
                timing = msg.get("timing", {})
                rtf = timing.get("total", 0) / dur if dur > 0 else 0
                ttft = timing.get("tower", 0) + timing.get("pp", 0) + 1.0 / 25.97
                print(f"  result: {msg.get('target', '')[:80]}")
                print(f"  耗时: {msg.get('seconds')}s, RTF={rtf:.2f}, 首字延迟≈{ttft:.2f}s")
                if timing:
                    print(f"  分阶段: wav={timing['wav']}s tower={timing['tower']}s "
                          f"tok={timing['tok']}s embd={timing['embd']}s "
                          f"pp={timing['pp']}s tg={timing['tg']}s split={timing['split']}s")
                    print(f"  token: n_speech={timing.get('n_speech')} "
                          f"n_prompt={timing.get('n_prompt')} n_gen={timing.get('n_gen')}")
                real_results.append({"name": wav_name, "dur": dur, "rtf": rtf,
                                     "ttft": ttft, **timing})
                break
            elif msg.get("type") == "error":
                print(f"  ERROR: {msg.get('message')}")
                break

    if real_results:
        print("\n=== 真实语音汇总 ===")
        print(f"{'文件':>12} | {'时长':>6} | {'RTF':>6} | {'首字':>6} | {'tower':>6} | {'pp':>6} | {'tg':>6} | {'n_gen':>5}")
        print("-" * 85)
        for r in real_results:
            print(f"{r['name']:>12} | {r['dur']:>5.1f}s | {r['rtf']:>6.2f} | {r['ttft']:>6.2f} | "
                  f"{r.get('tower',0):>6.3f} | {r.get('pp',0):>6.3f} | {r.get('tg',0):>6.3f} | "
                  f"{r.get('n_gen',0):>5}")

    send({"msg": "quit"})
    proc.wait(timeout=10)

if __name__ == "__main__":
    main()