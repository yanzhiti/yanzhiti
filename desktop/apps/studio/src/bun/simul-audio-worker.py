"""
Hy-SimulMT 音频同传 Python worker。

协议（JSON-Lines over stdio）：
  入站: {"msg": "load", "gguf": "...", "audio_tower": "...", "config": "..."}
        {"msg": "translate", "id": 1, "wav_b64": "...", "direction": "zh-en"}
        {"msg": "quit"}
  出站: {"type": "phase", "phase": "loading"}
        {"type": "loaded", "seconds": 8.2}
        {"type": "partial", "id": 1, "text": "Hello"}
        {"type": "result", "id": 1, "source": "...", "target": "...", "seconds": 2.5}
        {"type": "error", "id": 1, "message": "..."}
"""
import base64, ctypes, gc, io, json, os, sys, time, wave
import numpy as np

from crash_predictor import predict_reload_action, LABEL_NAMES

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()

def log(msg):
    sys.stderr.write(f"[simul-audio] {msg}\n")
    sys.stderr.flush()

try:
    import torch
    import torch.nn as nn
    from safetensors import safe_open
    from llama_cpp import Llama, llama_cpp
    from llama_cpp._internals import LlamaBatch
    from simulst_mm.model.audio_tower import AudioTower, speech_tokens_from_num_samples, MAX_SAMPLES
    from simulst_mm.model.audio_encoder import AudioEncoderConfig
    from transformers import WhisperFeatureExtractor
    import gguf
except ImportError as e:
    send({"type": "error", "message": f"依赖缺失: {e}"})
    sys.exit(1)

if not torch.xpu.is_available():
    send({"type": "error", "message": "Intel XPU 不可用，同传模型必须加载到 XPU，拒绝 fallback 到 CPU。请检查 Intel GPU 驱动与 torch.xpu 支持。"})
    sys.exit(1)
DEVICE = torch.device("xpu")
DTYPE = torch.float16

llm = None
tower = None
embd_matrix = None
n_embd = 0
clear_kv_count = 0
ctx_reload_count = 0
last_direction = None
same_dir_streak = 0


_gguf_path = None
fe = WhisperFeatureExtractor(
    feature_size=128, sampling_rate=16000, hop_length=160, n_fft=400,
    chunk_length=30, n_samples=480000, padding_value=0.0,
    return_attention_mask=True, dither=0.0, nb_max_frames=3000,
)

EOT_IDS = {120008, 120025, 120001}
AUDIO_TOKEN_ID = 120023
SRC_STR = "<｜hy_place▁holder▁no▁790｜>"
TGT_STR = "<｜hy_place▁holder▁no▁791｜>"
EOT_STR = "<｜hy_EOT｜>"
EOS_STR = "<｜hy_end▁of▁sentence｜>"
INSTRUCTIONS = {
    "zh-en": "请完成下面的同声传译任务，将陆续收到的语音翻译成英文。请结合上下文边听边译，输出能够确定的译文，不必等待整句结束。",
    "en-zh": "请完成下面的同声传译任务，将陆续收到的语音翻译成中文。请结合上下文边听边译，输出能够确定的译文，不必等待整句结束。",
}


def load_models(gguf_path, audio_tower_path, config_path):
    global llm, tower, embd_matrix, n_embd, clear_kv_count, _gguf_path
    t0 = time.time()
    _gguf_path = gguf_path
    send({"type": "phase", "phase": "loading", "message": "加载 LLM..."})
    llm = Llama(model_path=gguf_path, n_ctx=4096, n_batch=512, verbose=True, n_gpu_layers=40)
    n_embd = llm.n_embd()
    n_vocab = llm._n_vocab
    log(f"LLM loaded: vocab={n_vocab}, embd={n_embd}, {time.time()-t0:.1f}s")

    send({"type": "phase", "phase": "loading", "message": "加载 token embeddings..."})
    r = gguf.GGUFReader(gguf_path, mode="r")
    for t in r.tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        if nm == "token_embd.weight":
            embd_matrix = np.ascontiguousarray(gguf.dequantize(t.data, t.tensor_type), dtype=np.float32)
            break
    if embd_matrix is None:
        raise RuntimeError("token_embd.weight not found in GGUF")
    embd_matrix = torch.from_numpy(embd_matrix).to(DEVICE).contiguous()
    gc.collect()

    send({"type": "phase", "phase": "loading", "message": "加载 AudioTower..."})
    with open(config_path, encoding="utf-8") as f:
        config = json.load(f)
    audio_cfg = config["audio_config"]
    enc_cfg = AudioEncoderConfig.from_dict(audio_cfg)
    tower = AudioTower(
        enc_cfg,
        llm_dim=int(audio_cfg.get("llm_dim", config["hidden_size"])),
        fsk_size=int(audio_cfg.get("fsk_size", 2)),
    )
    weights = {}
    with safe_open(audio_tower_path, framework="pt") as st:
        for k in st.keys():
            clean = k[len("audio_tower."):] if k.startswith("audio_tower.") else k
            weights[clean] = st.get_tensor(k)
    missing, unexpected = tower.load_state_dict(weights, strict=False)
    del weights
    gc.collect()
    if missing:
        log(f"WARNING missing keys: {missing[:3]}...")
    if unexpected:
        log(f"WARNING unexpected keys: {unexpected[:3]}...")
    tower = tower.to(DEVICE).to(DTYPE).eval()
    log(f"AudioTower loaded, {time.time()-t0:.1f}s total")
    send({"type": "loaded", "seconds": round(time.time() - t0, 1)})


def decode_wav(wav_bytes):
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return audio, sr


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
    global clear_kv_count
    mem = llama_cpp.llama_get_memory(llm._ctx.ctx)
    if mem:
        llama_cpp.llama_memory_clear(mem, True)
    clear_kv_count += 1


def reload_llm(force_full=None):
    global llm, n_embd, clear_kv_count, ctx_reload_count
    t0 = time.time()
    ctx_reload_count += 1
    do_full = force_full if force_full is not None else (ctx_reload_count % 3 == 0)
    if do_full:
        send({"type": "phase", "phase": "reloading", "message": "全量重载 LLM（定期彻底重置 Vulkan）..."})
        t1 = time.time()
        del llm
        gc.collect()
        llm = Llama(model_path=_gguf_path, n_ctx=4096, n_batch=512, verbose=False, n_gpu_layers=40)
        n_embd = llm.n_embd()
        gc.collect()
        clear_kv_count = 0
        elapsed = time.time() - t0
        send({"type": "phase", "phase": "ready", "message": f"LLM 全量重载完成（{elapsed:.1f}s）"})
        log(f"LLM full reloaded in {elapsed:.1f}s, clear_kv_count reset")
    else:
        send({"type": "phase", "phase": "reloading", "message": "重置 KV cache..."})
        old_ctx = llm._ctx
        del old_ctx
        gc.collect()
        from llama_cpp import internals
        llm._ctx = internals.LlamaContext(model=llm._model, params=llm.context_params, verbose=False)
        n_embd = llm.n_embd()
        gc.collect()
        clear_kv_count = 0
        elapsed = time.time() - t0
        send({"type": "phase", "phase": "ready", "message": f"KV cache 重置完成（{elapsed:.1f}s）"})
        log(f"LLM ctx reloaded in {elapsed:.1f}s, clear_kv_count reset")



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


def embd_decode_safe(batch, embeddings, n_past):
    """分批 decode（每批 <= 480 token），突破 LlamaBatch 512 容量上限。"""
    n = len(embeddings)
    CHUNK = 480
    off = 0
    logits = None
    while off < n:
        cur = embeddings[off:off + CHUNK]
        logits = embd_decode(batch, cur, n_past + off)
        off += len(cur)
    return logits


def translate_audio(wav_b64, direction="zh-en", req_id=0):

    t0 = time.time()
    wav_bytes = base64.b64decode(wav_b64)
    audio_np, sr = decode_wav(wav_bytes)
    if sr != 16000:
        send({"type": "error", "id": req_id, "message": f"采样率需为 16kHz，收到 {sr}Hz"})
        return
    if len(audio_np) > MAX_SAMPLES:
        audio_np = audio_np[:MAX_SAMPLES]
    t_wav = time.time()

    mel = extract_mel(audio_np, sr=16000)
    mel_dev = mel.to(DEVICE).to(DTYPE)
    feature_lens = torch.tensor([mel.shape[1]], dtype=torch.long, device=DEVICE)
    with torch.no_grad():
        speech_embd, speech_lens = tower(mel_dev.contiguous(), feature_lens)
    speech_embd_np = speech_embd.float().cpu().numpy().astype(np.float32)
    n_speech = speech_embd_np.shape[0]
    torch.xpu.synchronize()
    t_tower = time.time()

    n_expected = speech_tokens_from_num_samples(len(audio_np))
    if n_speech != n_expected:
        send({"type": "error", "id": req_id,
              "message": f"speech token count mismatch: {n_speech} != {n_expected}"})
        return

    instruction = INSTRUCTIONS.get(direction, INSTRUCTIONS["zh-en"])

    audio_begin = '<｜hy_place▁holder▁no▁6｜>'
    audio_token = '<｜hy_place▁holder▁no▁5｜>'
    audio_end = '<｜hy_place▁holder▁no▁8｜>'
    audio_expanded = audio_begin + audio_token * n_speech + audio_end
    prompt = (
        '<｜hy_begin▁of▁sentence｜>'
        '<｜reasoning_mode｜>reasoning_effort:no_think'
        '<｜hy_User｜>'
        + audio_expanded
        + instruction
        + '<｜hy_Assistant｜>'
        + SRC_STR
    )
    tokens = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
    placeholder_positions = [i for i, t in enumerate(tokens) if t == AUDIO_TOKEN_ID]
    t_tok = time.time()

    prompt_embds = embd_matrix[tokens].cpu().numpy().copy()
    for idx, pos in enumerate(placeholder_positions):
        prompt_embds[pos] = speech_embd_np[idx]
    t_embd = time.time()

    embd_batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)
    clear_kv()
    logits = embd_decode(embd_batch, prompt_embds, n_past=0)
    n_past = len(prompt_embds)
    t_pp = time.time()

    generated = []
    max_new = 128
    last_partial_len = 0
    for step in range(max_new):
        next_tok = int(np.argmax(logits))
        generated.append(next_tok)
        if next_tok in EOT_IDS:
            break
        next_embd = embd_matrix[next_tok:next_tok + 1].cpu().numpy()
        logits = embd_decode(embd_batch, next_embd, n_past=n_past)
        n_past += 1
        if (step + 1) % 5 == 0:
            partial_text = llm.detokenize(generated).decode("utf-8", errors="replace")
            if len(partial_text) > last_partial_len:
                send({"type": "partial", "id": req_id, "text": partial_text})
                last_partial_len = len(partial_text)
    t_tg = time.time()

    raw = llm.detokenize(generated).decode("utf-8", errors="replace")
    source, target = split_interleave(raw, direction)

    elapsed = time.time() - t0
    timing = {
        "wav": round(t_wav - t0, 3),
        "tower": round(t_tower - t_wav, 3),
        "tok": round(t_tok - t_tower, 3),
        "embd": round(t_embd - t_tok, 3),
        "pp": round(t_pp - t_embd, 3),
        "tg": round(t_tg - t_pp, 3),
        "split": round(elapsed - (t_tg - t0), 3),
        "total": round(elapsed, 3),
        "n_speech": n_speech,
        "n_prompt": len(prompt_embds),
        "n_gen": len(generated),
    }
    send({"type": "result", "id": req_id, "source": source, "target": target,
          "raw": raw, "seconds": round(elapsed, 2), "timing": timing})


def split_interleave(raw, direction):
    text = raw
    if text.endswith(EOT_STR):
        text = text[: -len(EOT_STR)]
    if text.endswith(EOS_STR):
        text = text[: -len(EOS_STR)]
    if text.startswith(SRC_STR):
        text = text[len(SRC_STR):]
    if TGT_STR in text:
        source, target = text.split(TGT_STR, 1)
        return source.strip(), target.strip()
    return "", text.strip()


# ── 流式分块会话 ──────────────────────────────────────────────
FIRST_CHUNK_SAMPLES = 12_800   # 800ms @ 16kHz（统一 800ms，首字延迟优先）
LATER_CHUNK_SAMPLES = 12_800   # 800ms @ 16kHz

class AudioSession:
    def __init__(self, direction):
        self.direction = direction
        self.audio_embds = []      # list of np.ndarray (n_speech_i, embd)
        self.source_text = ""
        self.target_text = ""

sessions: dict[int, AudioSession] = {}


def session_push(req_id, wav_b64):
    sess = sessions.get(req_id)
    if sess is None:
        send({"type": "error", "id": req_id, "message": "会话不存在"})
        return
    t0 = time.time()
    wav_bytes = base64.b64decode(wav_b64)
    audio_np, sr = decode_wav(wav_bytes)
    if sr != 16000:
        send({"type": "error", "id": req_id, "message": f"采样率需为 16kHz，收到 {sr}Hz"})
        return
    t_wav = time.time()

    mel = extract_mel(audio_np, sr=16000)
    mel_dev = mel.to(DEVICE).to(DTYPE)
    feature_lens = torch.tensor([mel.shape[1]], dtype=torch.long, device=DEVICE)
    with torch.no_grad():
        speech_embd, _ = tower(mel_dev.contiguous(), feature_lens)
    sess.audio_embds.append(speech_embd.float().cpu().numpy().astype(np.float32))
    torch.xpu.synchronize()
    t_tower = time.time()

    MAX_ACCUM_CHUNKS = 6
    if len(sess.audio_embds) > MAX_ACCUM_CHUNKS:
        sess.audio_embds = sess.audio_embds[-MAX_ACCUM_CHUNKS:]

    all_embds = np.concatenate(sess.audio_embds, axis=0)
    n_total = all_embds.shape[0]

    instruction = INSTRUCTIONS.get(sess.direction, INSTRUCTIONS["zh-en"])
    audio_begin = '<｜hy_place▁holder▁no▁6｜>'
    audio_token = '<｜hy_place▁holder▁no▁5｜>'
    audio_end = '<｜hy_place▁holder▁no▁8｜>'
    audio_expanded = audio_begin + audio_token * n_total + audio_end
    prompt = (
        '<｜hy_begin▁of▁sentence｜>'
        '<｜reasoning_mode｜>reasoning_effort:no_think'
        '<｜hy_User｜>'
        + audio_expanded
        + instruction
        + '<｜hy_Assistant｜>'
        + SRC_STR
    )
    tokens = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
    placeholder_positions = [i for i, t in enumerate(tokens) if t == AUDIO_TOKEN_ID]
    if len(placeholder_positions) != n_total:
        send({"type": "error", "id": req_id,
              "message": f"placeholder count mismatch: {len(placeholder_positions)} != {n_total}"})
        return
    t_tok = time.time()

    prompt_embds = embd_matrix[tokens].cpu().numpy().copy()
    for idx, pos in enumerate(placeholder_positions):
        prompt_embds[pos] = all_embds[idx]
    t_embd = time.time()

    embd_batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)
    clear_kv()
    logits = embd_decode_safe(embd_batch, prompt_embds, n_past=0)
    n_past = len(prompt_embds)
    t_pp = time.time()

    generated = []
    max_new = 128
    for step in range(max_new):
        next_tok = int(np.argmax(logits))
        if next_tok < 0 or next_tok >= llm._n_vocab:
            send({"type": "error", "id": req_id,
                  "message": f"token id 越界: {next_tok} (vocab={llm._n_vocab}), step={step}"})
            return
        generated.append(next_tok)
        if next_tok in EOT_IDS:
            break
        next_embd = embd_matrix[next_tok:next_tok + 1].cpu().numpy()
        logits = embd_decode(embd_batch, next_embd, n_past=n_past)
        n_past += 1
    t_tg = time.time()

    raw = llm.detokenize(generated).decode("utf-8", errors="replace")
    source, target = split_interleave(raw, sess.direction)
    elapsed = time.time() - t0

    if target and len(target) > len(sess.target_text):
        send({"type": "partial", "id": req_id, "text": target})
    sess.source_text = source
    sess.target_text = target

    xpu_alloc = torch.xpu.memory_allocated() / 1024**3
    xpu_reserved = torch.xpu.memory_reserved() / 1024**3
    timing = {
        "wav": round(t_wav - t0, 3),
        "tower": round(t_tower - t_wav, 3),
        "tok": round(t_tok - t_tower, 3),
        "embd": round(t_embd - t_tok, 3),
        "pp": round(t_pp - t_embd, 3),
        "tg": round(t_tg - t_pp, 3),
        "split": round(elapsed - (t_tg - t0), 3),
        "total": round(elapsed, 3),
        "n_chunks": len(sess.audio_embds),
        "n_total_speech": n_total,
        "n_prompt": len(prompt_embds),
        "n_gen": len(generated),
        "xpu_alloc_gb": round(xpu_alloc, 2),
        "xpu_reserved_gb": round(xpu_reserved, 2),
    }
    send({"type": "chunk_result", "id": req_id,
          "source": source, "target": target, "seconds": round(elapsed, 2),
          "timing": timing})


def main():
    global llm, tower
    log("worker started, waiting for commands...")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError as e:
            log(f"invalid JSON: {e}")
            continue
        msg = cmd.get("msg")
        if msg == "load":
            try:
                load_models(cmd["gguf"], cmd["audio_tower"], cmd["config"])
            except Exception as e:
                send({"type": "error", "message": f"加载失败: {e}"})
        elif msg == "translate":
            req_id = cmd.get("id", 0)
            if llm is None or tower is None:
                send({"type": "error", "id": req_id, "message": "模型未加载"})
                continue
            try:
                direction = cmd.get("direction", "zh-en")
                wav_b64 = cmd["wav_b64"]
                wav_bytes = base64.b64decode(wav_b64)
                audio_sec = max(0.0, (len(wav_bytes) - 44) / 32000.0)
                direction_alternating = 1 if last_direction is not None and direction != last_direction else 0
                action = predict_reload_action(
                    clear_kv_count, ctx_reload_count, audio_sec,
                    direction_alternating, 1, same_dir_streak,
                )
                if action > 0:
                    try:
                        reload_llm(force_full=(action == 2))
                        log(f"决策树: {LABEL_NAMES[action]} (ckv={clear_kv_count}, reload={ctx_reload_count}, audio={audio_sec:.1f}s, alt={direction_alternating}, streak={same_dir_streak})")
                    except Exception as e:
                        send({"type": "error", "id": req_id, "message": f"LLM 重载失败: {e}"})
                        continue
                if last_direction == direction:
                    same_dir_streak += 1
                else:
                    same_dir_streak = 1
                last_direction = direction
                translate_audio(wav_b64, direction, req_id)
            except Exception as e:
                send({"type": "error", "id": req_id, "message": str(e)})
        elif msg == "session_start":
            req_id = cmd.get("id", 0)
            if llm is None or tower is None:
                send({"type": "error", "id": req_id, "message": "模型未加载"})
                continue
            direction = cmd.get("direction", "zh-en")
            direction_alternating = 1 if last_direction is not None and direction != last_direction else 0
            action = predict_reload_action(
                clear_kv_count, ctx_reload_count, 0.0,
                direction_alternating, 0, same_dir_streak,
            )
            if action > 0:
                try:
                    reload_llm(force_full=(action == 2))
                    log(f"决策树(session_start): {LABEL_NAMES[action]} (ckv={clear_kv_count}, reload={ctx_reload_count}, alt={direction_alternating}, streak={same_dir_streak})")
                except Exception as e:
                    send({"type": "error", "id": req_id, "message": f"LLM 重载失败: {e}"})
                    continue
            sessions[req_id] = AudioSession(direction)
            send({"type": "session_ready", "id": req_id})
        elif msg == "session_push":
            req_id = cmd.get("id", 0)
            try:
                session_push(req_id, cmd["wav_b64"])
            except Exception as e:
                send({"type": "error", "id": req_id, "message": str(e)})
        elif msg == "session_finish":
            req_id = cmd.get("id", 0)
            sess = sessions.pop(req_id, None)
            if sess is not None:
                send({"type": "session_done", "id": req_id,
                      "source": sess.source_text, "target": sess.target_text})
        elif msg == "quit":
            log("quitting...")
            break
        else:
            log(f"unknown msg: {msg}")

    if llm is not None:
        del llm
    log("worker exited")


if __name__ == "__main__":
    main()