"""
用真实 AudioTower + 真实音频做不带 reload 的翻译压力测试。
目标：复现 ~15 次 clear_kv 累积崩溃，定位精确崩溃点。

关键差异 vs bisect 实验脚本：
  - 真实 AudioTower 推理（PyTorch XPU 操作）
  - 真实 speech embeddings
  - embd_matrix 是 XPU tensor，每次 tg 做 .cpu().numpy() 转换
  - torch.xpu.synchronize() 调用
"""
import gc, ctypes, json, os, sys, time, wave
import numpy as np

GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"
TEST_WAV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test-audio", "test-zh.wav")

import torch
import torch.nn as nn
from safetensors import safe_open
from llama_cpp import Llama, llama_cpp
from llama_cpp._internals import LlamaBatch
from simulst_mm.model.audio_tower import AudioTower, speech_tokens_from_num_samples, MAX_SAMPLES
from simulst_mm.model.audio_encoder import AudioEncoderConfig
from transformers import WhisperFeatureExtractor
import gguf

DEVICE = torch.device("xpu")
DTYPE = torch.float16

print("加载 LLM (ngl=40, n_ctx=4096)...")
t0 = time.time()
llm = Llama(model_path=GGUF, n_ctx=4096, n_batch=512, verbose=False, n_gpu_layers=40)
n_embd = llm.n_embd()
print(f"LLM: {time.time()-t0:.1f}s, n_embd={n_embd}")

print("加载 token embeddings...")
r = gguf.GGUFReader(GGUF, mode="r")
embd_matrix_np = None
for t in r.tensors:
    nm = t.name.decode() if isinstance(t.name, bytes) else t.name
    if nm == "token_embd.weight":
        embd_matrix_np = np.ascontiguousarray(gguf.dequantize(t.data, t.tensor_type), dtype=np.float32)
        break
embd_matrix = torch.from_numpy(embd_matrix_np).to(DEVICE).contiguous()
gc.collect()

print("加载 AudioTower...")
with open(CONFIG, encoding="utf-8") as f:
    config = json.load(f)
audio_cfg = config["audio_config"]
enc_cfg = AudioEncoderConfig.from_dict(audio_cfg)
tower = AudioTower(
    enc_cfg,
    llm_dim=int(audio_cfg.get("llm_dim", config["hidden_size"])),
    fsk_size=int(audio_cfg.get("fsk_size", 2)),
)
sd = {}
with safe_open(AUDIO_TOWER, framework="pt") as f:
    for k in f.keys():
        clean = k[len("audio_tower."):] if k.startswith("audio_tower.") else k
        sd[clean] = f.get_tensor(k)
missing, unexpected = tower.load_state_dict(sd, strict=False)
del sd
gc.collect()
if missing:
    print(f"  WARNING missing keys: {missing[:3]}...")
if unexpected:
    print(f"  WARNING unexpected keys: {unexpected[:3]}...")
tower = tower.to(DEVICE).to(DTYPE).eval()
torch.xpu.empty_cache()

fe = WhisperFeatureExtractor(
    feature_size=128, sampling_rate=16000, hop_length=160, n_fft=400,
    chunk_length=30, n_samples=480000, padding_value=0.0,
    return_attention_mask=True, dither=0.0, nb_max_frames=3000,
)

EOT_IDS = {120008, 120025, 120001}
AUDIO_TOKEN_ID = 120023
SRC_STR = "<｜hy_place▁holder▁no▁790｜>"
instruction = "请完成下面的同声传译任务，将陆续收到的语音翻译成英文。请结合上下文边听边译，输出能够确定的译文，不必等待整句结束。"
audio_begin = '<｜hy_place▁holder▁no▁6｜>'
audio_token = '<｜hy_place▁holder▁no▁5｜>'
audio_end = '<｜hy_place▁holder▁no▁8｜>'
bos = '<｜hy_begin▁of▁sentence｜>'
reasoning = '<｜reasoning_mode｜>reasoning_effort:no_think'
user_tag = '<｜hy_User｜>'
asst_tag = '<｜hy_Assistant｜>'


def extract_mel(audio_np, sr=16000, hop_length=160):
    mel_length = -(-len(audio_np) // hop_length) * hop_length
    extracted = fe(
        [audio_np],
        sampling_rate=sr,
        return_attention_mask=True,
        padding="max_length",
        max_length=mel_length,
        return_tensors="pt",
    )
    length = int(extracted["attention_mask"].sum())
    return extracted["input_features"][0, :, :length].contiguous()


def clear_kv():
    mem = llama_cpp.llama_get_memory(llm._ctx.ctx)
    if mem:
        llama_cpp.llama_memory_clear(mem, True)


def embd_decode(batch, embeddings, n_past):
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
    ctypes.memmove(b.embd, flat.ctypes.data, flat.nbytes)
    ret = llama_cpp.llama_decode(llm._ctx.ctx, b)
    if ret != 0:
        raise RuntimeError(f"decode returned {ret} at n_past={n_past}, n={n}")
    return np.ctypeslib.as_array(llm._ctx.get_logits(), shape=(llm._n_vocab,)).copy()


with wave.open(TEST_WAV, "rb") as wf:
    sr = wf.getframerate()
    audio_np = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
if len(audio_np) > MAX_SAMPLES:
    audio_np = audio_np[:MAX_SAMPLES]
print(f"音频: {len(audio_np)/sr:.1f}s, {len(audio_np)} samples")

mel = extract_mel(audio_np, sr=16000)
mel_dev = mel.to(DEVICE).to(DTYPE)
feature_lens = torch.tensor([mel.shape[1]], dtype=torch.long, device=DEVICE)
with torch.no_grad():
    speech_embd, speech_lens = tower(mel_dev.contiguous(), feature_lens)
speech_embd_np = speech_embd.float().cpu().numpy().astype(np.float32)
n_speech = speech_embd_np.shape[0]
torch.xpu.synchronize()
print(f"AudioTower: {n_speech} speech tokens")

audio_expanded = audio_begin + audio_token * n_speech + audio_end
prompt = bos + reasoning + user_tag + audio_expanded + instruction + asst_tag + SRC_STR
tokens = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
placeholder_positions = [i for i, t in enumerate(tokens) if t == AUDIO_TOKEN_ID]

prompt_embds = embd_matrix[tokens].cpu().numpy().copy()
for idx, pos in enumerate(placeholder_positions):
    prompt_embds[pos] = speech_embd_np[idx]
print(f"Prompt: {len(prompt_embds)} tokens, {len(placeholder_positions)} placeholders")

batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)

N = 200
print(f"\n开始 {N} 次真实翻译（无 reload）...")
for i in range(N):
    t0 = time.time()
    try:
        clear_kv()
        logits = embd_decode(batch, prompt_embds, n_past=0)
        n_past = len(prompt_embds)
        n_gen = 0
        first_tok = -1
        for step in range(128):
            next_tok = int(np.argmax(logits))
            if n_gen == 0:
                first_tok = next_tok
            n_gen += 1
            if next_tok in EOT_IDS:
                break
            next_embd = embd_matrix[next_tok:next_tok + 1].cpu().numpy()
            logits = embd_decode(batch, next_embd, n_past=n_past)
            n_past += 1
        elapsed = time.time() - t0
        if i == 0:
            print(f"  #1 DEBUG: first_tok={first_tok}, n_gen={n_gen}")
        if (i + 1) % 20 == 0 or i < 3:
            print(f"  #{i+1}: {elapsed:.2f}s n_gen={n_gen}")
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  #{i+1}: 崩溃 @ {elapsed:.2f}s - {e}")
        print(f"  >>> 在第 {i+1} 次翻译崩溃")
        break
else:
    print(f"\n全部 {N} 次翻译完成，未崩溃")