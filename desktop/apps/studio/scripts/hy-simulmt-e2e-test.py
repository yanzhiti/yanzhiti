"""
Hy-SimulMT-30B 端到端音频同传测试（使用官方 simulst_mm AudioTower）。

流程：SAPI TTS → 16kHz WAV → WhisperFeatureExtractor → AudioTower → embd 注入 LLM → 生成翻译。
"""
import ctypes, json, math, os, subprocess, sys, time, wave
import numpy as np
import torch
import torch.nn as nn
import gguf
from safetensors import safe_open
from llama_cpp import Llama, llama_cpp
from llama_cpp._internals import LlamaBatch
import imageio_ffmpeg
import win32com.client

from simulst_mm.model.audio_tower import AudioTower, speech_tokens_from_num_samples, mel_frames_from_num_samples
from simulst_mm.model.audio_encoder import AudioEncoderConfig, encoder_frames_from_mel_frames

HOME = os.path.expanduser("~")
GGUF = os.path.normpath(os.path.join(
    HOME, ".lmstudio", "models", "tencent", "Hy-SimulMT-30B-A3B-Interleave-GGUF",
    "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf",
))
AUDIO_TOWER = os.path.join(
    HOME, ".cache/hf-simulmt/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/model-audio-tower.safetensors",
)
CONFIG_CACHE = os.path.join(
    HOME, ".cache/hf-test/models--tencent--Hy-SimulMT-30B-A3B-Interleave",
    "snapshots/e988e52e19ec4002e2763ec46fdff997c68fe859/config.json",
)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
DEVICE = torch.device("cpu")


def load_audio_config():
    with open(CONFIG_CACHE, encoding="utf-8") as f:
        return json.load(f)


def build_audio_tower(config):
    audio_cfg = config["audio_config"]
    enc_cfg = AudioEncoderConfig.from_dict(audio_cfg)
    tower = AudioTower(
        enc_cfg,
        llm_dim=int(audio_cfg.get("llm_dim", config["hidden_size"])),
        fsk_size=int(audio_cfg.get("fsk_size", 2)),
    )
    weights = {}
    with safe_open(AUDIO_TOWER, framework="pt") as st:
        for k in st.keys():
            clean = k[len("audio_tower."):] if k.startswith("audio_tower.") else k
            weights[clean] = st.get_tensor(k)
    missing, unexpected = tower.load_state_dict(weights, strict=False)
    if missing:
        print(f"   WARNING missing keys: {missing[:5]}...")
    if unexpected:
        print(f"   WARNING unexpected keys: {unexpected[:5]}...")
    return tower


def extract_mel_official(waveform_np, sr=16000, hop_length=160):
    from transformers import WhisperFeatureExtractor
    fe = WhisperFeatureExtractor(
        feature_size=128, sampling_rate=sr, hop_length=hop_length, n_fft=400,
        chunk_length=30, n_samples=480000, padding_value=0.0,
        return_attention_mask=True, dither=0.0, nb_max_frames=3000,
    )
    mel_length = -(-len(waveform_np) // hop_length) * hop_length
    extracted = fe(
        [waveform_np],
        sampling_rate=sr,
        return_attention_mask=True,
        padding="max_length",
        max_length=mel_length,
        return_tensors="pt",
    )
    length = int(extracted["attention_mask"].sum())
    mel = extracted["input_features"][0, :, :length].contiguous()
    return mel


def generate_tts_sapi(text, out_path):
    speak = win32com.client.Dispatch('SAPI.SpVoice')
    for v in speak.GetVoices():
        if 'ZH' in v.Id:
            speak.Voice = v
            break
    stream = win32com.client.Dispatch('SAPI.SpFileStream')
    stream.Open(out_path, 3, False)
    speak.AudioOutputStream = stream
    speak.Speak(text)
    stream.Close()


def load_audio(path, sr=16000):
    resampled = path.replace(".wav", "_16k.wav")
    subprocess.run([FFMPEG, "-y", "-i", path, "-ar", str(sr), "-ac", "1",
                    "-f", "wav", resampled], capture_output=True)
    with wave.open(resampled, "rb") as wf:
        sr2 = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    audio_np = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return audio_np, sr2


def load_token_embd(gguf_path):
    r = gguf.GGUFReader(gguf_path, mode="r")
    for t in r.tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        if nm == "token_embd.weight":
            return np.ascontiguousarray(gguf.dequantize(t.data, t.tensor_type), dtype=np.float32)
    raise RuntimeError("token_embd.weight not found")


def clear_kv(llm):
    mem = llama_cpp.llama_get_memory(llm._ctx.ctx)
    if mem:
        llama_cpp.llama_memory_clear(mem, True)


def embd_decode(llm, batch, embeddings, n_past):
    n = len(embeddings)
    b = batch.batch
    b.n_tokens = n
    for i in range(n):
        b.pos[i] = n_past + i
        b.seq_id[i][0] = 0
        b.n_seq_id[i] = 1
        b.logits[i] = False
    b.logits[n - 1] = True
    flat = np.ascontiguousarray(embeddings.reshape(-1), dtype=np.float32)
    for i in range(len(flat)):
        b.embd[i] = float(flat[i])
    ret = llama_cpp.llama_decode(llm._ctx.ctx, b)
    if ret != 0:
        raise RuntimeError(f"decode returned {ret} at n_past={n_past}, n={n}")
    return np.ctypeslib.as_array(llm._ctx.get_logits(), shape=(llm._n_vocab,)).copy()


def main():
    text_zh = "你好世界，今天天气很好。"
    print(f"1. 生成中文语音: '{text_zh}'")
    t0 = time.time()
    wav_path = os.path.join(HOME, "test_zh_sapi.wav")
    generate_tts_sapi(text_zh, wav_path)
    print(f"   {time.time()-t0:.1f}s, {os.path.getsize(wav_path)/1024:.0f}KB")

    print("\n2. 加载音频 + 重采样到 16kHz...")
    audio_np, sr = load_audio(wav_path)
    print(f"   {len(audio_np)} samples, {len(audio_np)/sr:.1f}s, sr={sr}")

    print("\n3. 构建官方 AudioTower + 加载权重...")
    t0 = time.time()
    config = load_audio_config()
    tower = build_audio_tower(config).to(DEVICE).to(torch.bfloat16).eval()
    print(f"   {time.time()-t0:.1f}s")

    print("\n4. 提取 mel-spec (官方 processing.py 方式)...")
    t0 = time.time()
    mel = extract_mel_official(audio_np, sr=16000, hop_length=160)
    print(f"   mel shape: {mel.shape} (128, T), {time.time()-t0:.1f}s")

    print("\n5. AudioTower 前向 → speech embeddings...")
    t0 = time.time()
    mel_dev = mel.to(DEVICE).to(torch.bfloat16)
    feature_lens = torch.tensor([mel.shape[1]], dtype=torch.long, device=DEVICE)
    with torch.no_grad():
        speech_embd, speech_lens = tower(mel_dev.contiguous(), feature_lens)
    speech_embd_np = speech_embd.float().cpu().numpy().astype(np.float32)
    n_speech = speech_embd_np.shape[0]
    print(f"   {time.time()-t0:.1f}s, speech embd: {speech_embd_np.shape} ({n_speech} tokens × 2048)")
    print(f"   std={speech_embd_np.std():.4f}, norm={np.linalg.norm(speech_embd_np, axis=1).mean():.4f}")

    print("\n6. 加载 LLM + token_embd 矩阵...")
    t0 = time.time()
    llm = Llama(model_path=GGUF, n_ctx=4096, n_batch=512, verbose=False, n_gpu_layers=0)
    n_embd = llm.n_embd()
    embd_matrix = load_token_embd(GGUF)
    print(f"   {time.time()-t0:.1f}s, vocab={llm._n_vocab}, embd={n_embd}")

    token_120023_embd = embd_matrix[120023]
    print(f"   token 120023: norm={np.linalg.norm(token_120023_embd):.4f}, std={token_120023_embd.std():.4f}")

    print("\n7. 构造 prompt (展开 audio placeholder)...")
    n_expected = speech_tokens_from_num_samples(len(audio_np))
    print(f"   audio samples={len(audio_np)}, expected speech tokens={n_expected}, actual={n_speech}")
    assert n_speech == n_expected, f"Mismatch: {n_speech} != {n_expected}"

    audio_begin = '<｜hy_place▁holder▁no▁6｜>'
    audio_token = '<｜hy_place▁holder▁no▁5｜>'
    audio_end = '<｜hy_place▁holder▁no▁8｜>'
    audio_expanded = audio_begin + audio_token * n_speech + audio_end
    prompt = (
        '<｜hy_begin▁of▁sentence｜>'
        '<｜reasoning_mode｜>reasoning_effort:no_think'
        '<｜hy_User｜>'
        + audio_expanded +
        'Translate to English.'
        '<｜hy_Assistant｜>\n'
    )
    tokens = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
    print(f"   prompt: {len(tokens)} tokens, {n_speech} audio placeholders")

    placeholder_positions = [i for i, t in enumerate(tokens) if t == 120023]
    print(f"   placeholder positions: {placeholder_positions[0]}..{placeholder_positions[-1]} ({len(placeholder_positions)} total)")

    print("\n8. 构建 embd 序列 (替换 audio placeholder)...")
    prompt_embds = embd_matrix[tokens].copy()
    for idx, pos in enumerate(placeholder_positions):
        prompt_embds[pos] = speech_embd_np[idx]
    print(f"   embd sequence: {prompt_embds.shape}")

    print("\n9. 生成翻译 (greedy)...")
    embd_batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)
    clear_kv(llm)
    logits = embd_decode(llm, embd_batch, prompt_embds, n_past=0)
    n_past = len(prompt_embds)

    generated = []
    eot_ids = {120008, 120025, 120001}
    max_new = 128
    t0 = time.time()
    for step in range(max_new):
        next_tok = int(np.argmax(logits))
        generated.append(next_tok)
        if next_tok in eot_ids:
            print(f"   EOT/EOS token {next_tok} at step {step}")
            break
        next_embd = embd_matrix[next_tok:next_tok+1]
        logits = embd_decode(llm, embd_batch, next_embd, n_past=n_past)
        n_past += 1
        if (step + 1) % 10 == 0:
            partial = llm.detokenize(generated).decode("utf-8", errors="replace")
            print(f"   step {step+1}: {partial}")

    elapsed = time.time() - t0
    result = llm.detokenize(generated).decode("utf-8", errors="replace")
    print(f"\n10. 结果 ({elapsed:.1f}s, {len(generated)} tokens):")
    print(f"    原文: {text_zh}")
    print(f"    译文: {result}")
    print(f"    token ids: {generated[:30]}...")


if __name__ == "__main__":
    main()