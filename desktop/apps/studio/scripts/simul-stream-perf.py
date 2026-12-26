"""
同传流式性能测试。
用真实语音切成 800ms chunk，逐个推给 session_push，测每个 chunk 耗时和累积延迟。
"""
import base64, io, json, os, subprocess, sys, time, wave, threading

import numpy as np

WORKER = os.path.join(os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py")
PYTHON = sys.executable

GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"

CHUNK_SAMPLES = 12800  # 800ms @ 16kHz

def load_wav(path):
    with open(path, "rb") as f:
        return f.read()

def split_chunks(wav_bytes, chunk_samples=CHUNK_SAMPLES):
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    audio = np.frombuffer(raw, dtype=np.int16)
    chunks = []
    for off in range(0, len(audio), chunk_samples):
        chunk = audio[off:off + chunk_samples]
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(chunk.tobytes())
        chunks.append(buf.getvalue())
    return chunks, len(audio) / sr

def main():
    test_dir = os.path.join(os.path.dirname(__file__), "test-audio")
    tests = [
        ("test-zh.wav", "zh-en"),
        ("test-en.wav", "en-zh"),
    ]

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
            return
        if msg.get("type") == "loaded":
            print(f"模型加载完成: {msg.get('seconds')}s\n")
            break
        if msg.get("type") == "error":
            print(f"加载失败: {msg.get('message')}")
            return
        if msg.get("type") == "phase":
            print(f"  phase: {msg.get('phase')} - {msg.get('message', '')}")

    all_results = []
    for wav_name, direction in tests:
        wav_path = os.path.join(test_dir, wav_name)
        if not os.path.exists(wav_path):
            continue
        wav = load_wav(wav_path)
        chunks, total_dur = split_chunks(wav)
        print(f"=== 流式测试 {wav_name} ({total_dur:.1f}s, {len(chunks)} chunks, {direction}) ===")

        send({"msg": "session_start", "id": 1, "direction": direction})
        while True:
            msg = recv(timeout=120)
            if msg is None:
                print(f"  session_start 失败: 无响应")
                break
            if msg.get("type") == "session_ready":
                break
            if msg.get("type") == "error":
                print(f"  session_start 失败: {msg}")
                break
            if msg.get("type") == "phase":
                print(f"  phase: {msg.get('message', '')}")
                continue
        else:
            continue

        chunk_results = []
        wall_start = time.time()
        for i, chunk_wav in enumerate(chunks):
            chunk_b64 = base64.b64encode(chunk_wav).decode()
            t_send = time.time() - wall_start
            send({"msg": "session_push", "id": 1, "wav_b64": chunk_b64})

            while True:
                msg = recv(timeout=60)
                if msg is None:
                    print(f"  chunk {i}: 无响应")
                    break
                if msg.get("type") == "partial":
                    pass
                elif msg.get("type") == "chunk_result":
                    timing = msg.get("timing", {})
                    t_recv = time.time() - wall_start
                    chunk_dur = (i + 1) * 0.8
                    print(f"  chunk {i+1}/{len(chunks)}: t={t_recv:.2f}s "
                          f"处理={msg.get('seconds')}s "
                          f"tower={timing.get('tower',0):.3f} "
                          f"pp={timing.get('pp',0):.3f} "
                          f"tg={timing.get('tg',0):.3f} "
                          f"n_gen={timing.get('n_gen',0)} "
                          f"xpu={timing.get('xpu_alloc_gb',0)}/{timing.get('xpu_reserved_gb',0)}GB "
                          f"target={msg.get('target','')[:40]}")
                    chunk_results.append({
                        "i": i, "wall": t_recv, "proc": msg.get("seconds"),
                        "target": msg.get("target", ""), **timing
                    })
                    break
                elif msg.get("type") == "error":
                    print(f"  chunk {i}: ERROR: {msg.get('message')}")
                    break

        send({"msg": "session_finish", "id": 1})
        msg = recv(timeout=10)
        if msg and msg.get("type") == "session_done":
            print(f"  最终: source={msg.get('source','')[:60]}")
            print(f"        target={msg.get('target','')[:60]}")

        wall_total = time.time() - wall_start
        print(f"  总墙钟: {wall_total:.2f}s, 音频: {total_dur:.1f}s, RTF={wall_total/total_dur:.2f}")
        all_results.append({"name": wav_name, "dur": total_dur, "wall": wall_total,
                           "chunks": chunk_results})
        print()

    print("=== 流式汇总 ===")
    for r in all_results:
        print(f"\n{r['name']} ({r['dur']:.1f}s, {len(r['chunks'])} chunks, RTF={r['wall']/r['dur']:.2f}):")
        print(f"  {'chunk':>5} | {'墙钟':>6} | {'处理':>6} | {'tower':>6} | {'pp':>6} | {'tg':>6} | {'n_gen':>5}")
        for c in r["chunks"]:
            print(f"  {c['i']+1:>5} | {c['wall']:>5.2f}s | {c['proc']:>5.2f}s | "
                  f"{c.get('tower',0):>6.3f} | {c.get('pp',0):>6.3f} | {c.get('tg',0):>6.3f} | "
                  f"{c.get('n_gen',0):>5}")

    send({"msg": "quit"})
    proc.wait(timeout=10)

if __name__ == "__main__":
    main()