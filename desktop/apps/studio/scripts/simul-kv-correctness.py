"""
KV cache 前缀复用正确性验证。

对比两种模式对同样 3 个音频 chunk 的翻译输出：
  - full_rebuild：每 chunk 清空 KV、完整 decode [前缀+所有audio+后缀]（旧逻辑）
  - kv_reuse   ：session_push 增量 decode（新逻辑，复用前缀+旧 audio 的 KV）

若两者输出一致 → KV 复用逻辑正确；kv_reuse 的 seconds 应更小。
"""
import base64, importlib.util, io, json, os, subprocess, sys, time, wave
import numpy as np
import torch
from llama_cpp._internals import LlamaBatch

HOME = os.path.expanduser("~")
WORKER = os.path.normpath(os.path.join(
    os.path.dirname(__file__), "..", "src", "bun", "simul-audio-worker.py"))
GGUF = os.path.normpath(os.path.join(
    HOME, ".lmstudio", "models", "tencent", "Hy-SimulMT-30B-A3B-Interleave-GGUF",
    "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf"))
AUDIO_TOWER = os.path.join(
    HOME, ".cache/hf-simulmt/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/model-audio-tower.safetensors")
CONFIG = os.path.join(
    HOME, ".cache/hf-test/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/config.json")

spec = importlib.util.spec_from_file_location("W", WORKER)
W = importlib.util.module_from_spec(spec)
spec.loader.exec_module(W)

_events = []
W.send = lambda obj: _events.append(obj)
W.log = lambda msg: None


def to_wav_bytes(np_audio):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)
        wf.writeframes((np.clip(np_audio, -1, 1) * 32768).astype(np.int16).tobytes())
    return buf.getvalue()


def audio_to_embd(np_audio):
    mel = W.extract_mel(np_audio, sr=16000)
    mel_dev = mel.to(W.DEVICE).to(W.DTYPE)
    fl = torch.tensor([mel.shape[1]], dtype=torch.long, device=W.DEVICE)
    with torch.no_grad():
        se, _ = W.tower(mel_dev.contiguous(), fl)
    return se.float().cpu().numpy().astype(np.float32)


def gen_prompt_embds(audio_embds, direction):
    all_embds = np.concatenate(audio_embds, axis=0)
    n_total = all_embds.shape[0]
    instruction = W.INSTRUCTIONS[direction]
    audio_expanded = '<｜hy_place▁holder▁no▁6｜>' + '<｜hy_place▁holder▁no▁5｜>' * n_total + '<｜hy_place▁holder▁no▁8｜>'
    prompt = ('<｜hy_begin▁of▁sentence｜>' '<｜reasoning_mode｜>reasoning_effort:no_think'
              '<｜hy_User｜>' + audio_expanded + instruction + '<｜hy_Assistant｜>' + W.SRC_STR)
    tokens = W.llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
    pp = [i for i, t in enumerate(tokens) if t == W.AUDIO_TOKEN_ID]
    pe = W.embd_matrix[tokens].copy()
    for idx, pos in enumerate(pp):
        pe[pos] = all_embds[idx]
    return pe


def generate_and_decode(prompt_embds, max_new=128):
    batch = LlamaBatch(n_tokens=512, embd=512 * W.n_embd, n_seq_max=512, verbose=False)
    W.clear_kv()
    logits = W.embd_decode_safe(batch, prompt_embds, 0)
    n_past = len(prompt_embds)
    generated = []
    for _ in range(max_new):
        nt = int(np.argmax(logits)); generated.append(nt)
        if nt in W.EOT_IDS:
            break
        logits = W.embd_decode(batch, W.embd_matrix[nt:nt + 1], n_past); n_past += 1
    raw = W.llm.detokenize(generated).decode("utf-8", errors="replace")
    return raw


def full_rebuild(chunk_wavs, direction):
    t0 = time.time()
    embds = [audio_to_embd(W.decode_wav(wb)[0]) for wb in chunk_wavs]
    pe = gen_prompt_embds(embds, direction)
    raw = generate_and_decode(pe)
    s, tgt = W.split_interleave(raw, direction)
    return s, tgt, time.time() - t0


def kv_reuse(chunk_wavs, direction):
    W.sessions[99] = W.AudioSession(direction)
    last = None
    for wb in chunk_wavs:
        _events.clear()
        W.session_push(99, base64.b64encode(wb).decode())
        for r in _events:
            if r.get("type") == "chunk_result":
                last = (r["source"], r["target"], r["seconds"])
    return last


def main():
    print("加载模型...")
    W.load_models(GGUF, AUDIO_TOWER, CONFIG)

    import win32com.client
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    text = "你好世界，今天天气很好，我们去公园散步吧。"
    wav_in = os.path.join(HOME, "_kvtest_zh.wav")
    wav_16k = os.path.join(HOME, "_kvtest_zh_16k.wav")
    sp = win32com.client.Dispatch('SAPI.SpVoice')
    for v in sp.GetVoices():
        if 'ZH' in v.Id:
            sp.Voice = v; break
    stm = win32com.client.Dispatch('SAPI.SpFileStream')
    stm.Open(wav_in, 3, False); sp.AudioOutputStream = stm; sp.Speak(text); stm.Close()
    subprocess.run([ffmpeg, "-y", "-i", wav_in, "-ar", "16000", "-ac", "1",
                    "-f", "wav", wav_16k], capture_output=True)
    with wave.open(wav_16k, "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    print(f"音频 {len(audio)/16000:.1f}s")

    cs = 12_800
    chunks = [audio[i * cs:(i + 1) * cs] for i in range(len(audio) // cs)]
    chunk_wavs = [to_wav_bytes(c) for c in chunks]
    print(f"切 {len(chunk_wavs)} 个 chunk（各 800ms）\n")

    direction = "zh-en"
    print("=== full_rebuild（旧：每 chunk 完整重建）===")
    full_out = []
    for i in range(1, len(chunk_wavs) + 1):
        s, t, dt = full_rebuild(chunk_wavs[:i], direction)
        full_out.append((s, t))
        print(f"  chunk 1..{i}: {dt:.2f}s  src='{s}'  tgt='{t}'")

    print("\n=== kv_reuse（新：KV 前缀复用）===")
    kv_out = []
    W.sessions[99] = W.AudioSession(direction)
    for i, wb in enumerate(chunk_wavs, 1):
        _events.clear()
        W.session_push(99, base64.b64encode(wb).decode())
        for r in _events:
            if r.get("type") == "chunk_result":
                kv_out.append((r["source"], r["target"]))
                print(f"  chunk {i}: {r['seconds']:.2f}s  src='{r['source']}'  tgt='{r['target']}'")

    print("\n=== 一致性对比 ===")
    all_ok = True
    for i, ((fs, ft), (ks, kt)) in enumerate(zip(full_out, kv_out), 1):
        ok = (fs == ks) and (ft == kt)
        all_ok = all_ok and ok
        print(f"  chunk 1..{i}: {'✓ 一致' if ok else '✗ 不一致'}")
        if not ok:
            print(f"    full: src='{fs}' tgt='{ft}'")
            print(f"    kv:   src='{ks}' tgt='{kt}'")
    print(f"\n结果: {'全部一致 ✓' if all_ok else '存在不一致 ✗'}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()