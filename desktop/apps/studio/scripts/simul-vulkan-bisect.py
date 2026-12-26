"""
Vulkan KV cache 损坏二分定位实验。

每次翻译 = 1x clear_kv + 1x pp decode + Nx tg decode。
崩溃在 ~15 次翻译后。本脚本通过 4 个实验精确定位是哪个操作组合导致 Vulkan 损坏。

实验 A：纯 clear_kv 100 次（不 decode）→ clear_kv 本身是否损坏？
实验 B：clear_kv + pp 100 次（不 tg）   → clear_kv + pp 是否损坏？
实验 C：clear_kv + pp + tg 100 次       → 完整翻译（对照，已知会崩）
实验 D：pp + tg 不 clear（大 n_ctx）    → 不 clear 时是否损坏？

每个实验在独立子进程中运行（Vulkan 崩溃会终止进程）。
"""
import json, os, subprocess, sys, time

PYTHON = r"C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

GGUF = r"C:\Users\LML\.lmstudio\models\XINGZIER\yanzhiti-SimulMT1.0\yanzhiti-SimulMT1.0.gguf"
AUDIO_TOWER = r"C:\Users\LML\.cache\hf-simulmt\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\model-audio-tower.safetensors"
CONFIG = r"C:\Users\LML\.cache\hf-test\models--tencent--Hy-SimulMT-30B-A3B-Interleave\snapshots\e988e52e19ec4002e2763ec46fdff997c68fe859\config.json"
TEST_WAV = os.path.join(SCRIPT_DIR, "test-audio", "test-zh.wav")

EXPERIMENTS = ["A", "B", "C", "D"]
N_ITERS = 100


def run_experiment(exp, n_iters):
    print(f"\n{'='*60}")
    print(f"实验 {exp}: 运行 {n_iters} 次迭代")
    print(f"{'='*60}")
    t0 = time.time()
    proc = subprocess.Popen(
        [PYTHON, os.path.abspath(__file__), "--run", exp, str(n_iters)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        cwd=SCRIPT_DIR,
    )
    stdout, stderr = proc.communicate(timeout=600)
    elapsed = time.time() - t0
    rc = proc.returncode

    print(f"退出码: {rc} ({'崩溃' if rc != 0 else '正常'})")
    print(f"耗时: {elapsed:.1f}s")
    if stdout:
        for line in stdout.strip().split("\n"):
            print(f"  [stdout] {line}")
    if stderr:
        stderr_lines = stderr.strip().split("\n")
        for line in stderr_lines[-20:]:
            print(f"  [stderr] {line}")
    return {"exp": exp, "rc": rc, "elapsed": round(elapsed, 1), "crashed": rc != 0}


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--run":
        exp = sys.argv[2]
        n_iters = int(sys.argv[3])
        run_single(exp, n_iters)
        return

    results = []
    for exp in EXPERIMENTS:
        r = run_experiment(exp, N_ITERS)
        results.append(r)
        if r["crashed"]:
            print(f"  >>> 实验 {exp} 在 {r['elapsed']}s 时崩溃")

    print(f"\n{'='*60}")
    print("汇总")
    print(f"{'='*60}")
    for r in results:
        status = "崩溃" if r["crashed"] else "通过"
        print(f"  实验 {r['exp']}: {status} (rc={r['rc']}, {r['elapsed']}s)")

    print("\n结论:")
    a, b, c, d = [r["crashed"] for r in results]
    if a:
        print("  → clear_kv 本身导致 Vulkan 损坏")
    elif b:
        print("  → clear_kv + pp decode 组合导致损坏（clear 后 pp 操作触发）")
    elif c:
        print("  → tg decode 在 clear_kv + pp 后导致损坏")
    else:
        print("  → 所有实验通过，可能需要更多迭代才能复现")
    if not d and c:
        print("  → 不 clear 时不崩，确认 clear_kv 是必要条件")


def run_single(exp, n_iters):
    import gc, ctypes, wave
    import numpy as np

    import torch
    from llama_cpp import Llama, llama_cpp
    from llama_cpp._internals import LlamaBatch
    import gguf

    DEVICE = torch.device("xpu")
    DTYPE = torch.float16

    print(f"加载 LLM (ngl=40, n_ctx=4096)...")
    t0 = time.time()
    llm = Llama(model_path=GGUF, n_ctx=4096, n_batch=512, verbose=False, n_gpu_layers=40)
    n_embd = llm.n_embd()
    print(f"LLM 加载完成: {time.time()-t0:.1f}s, n_embd={n_embd}")

    r = gguf.GGUFReader(GGUF, mode="r")
    embd_matrix = None
    for t in r.tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        if nm == "token_embd.weight":
            embd_matrix = np.ascontiguousarray(gguf.dequantize(t.data, t.tensor_type), dtype=np.float32)
            break
    embd_matrix_xpu = torch.from_numpy(embd_matrix).to(DEVICE).contiguous()
    gc.collect()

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

    def get_prompt_embds(n_speech=100):
        audio_expanded = audio_begin + audio_token * n_speech + audio_end
        prompt = bos + reasoning + user_tag + audio_expanded + instruction + asst_tag + SRC_STR
        tokens = llm.tokenize(prompt.encode("utf-8"), add_bos=False, special=True)
        prompt_embds = embd_matrix[tokens].copy()
        placeholder_positions = [i for i, t in enumerate(tokens) if t == AUDIO_TOKEN_ID]
        rng = np.random.RandomState(42)
        for idx, pos in enumerate(placeholder_positions):
            prompt_embds[pos] = rng.randn(n_embd).astype(np.float32) * 0.1
        return prompt_embds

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

    EOT_IDS = {120008, 120025, 120001}

    prompt_embds = get_prompt_embds(n_speech=100)
    print(f"Prompt embeddings: shape={prompt_embds.shape}")

    batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)

    if exp == "A":
        print(f"实验 A: 纯 clear_kv {n_iters} 次（不 decode）")
        for i in range(n_iters):
            clear_kv()
            if (i + 1) % 10 == 0:
                print(f"  iter {i+1}/{n_iters}: clear_kv ok")

    elif exp == "B":
        print(f"实验 B: clear_kv + pp {n_iters} 次（不 tg）")
        for i in range(n_iters):
            clear_kv()
            logits = embd_decode(batch, prompt_embds, n_past=0)
            if (i + 1) % 10 == 0:
                top_tok = int(np.argmax(logits))
                print(f"  iter {i+1}/{n_iters}: clear+pp ok, top_token={top_tok}")

    elif exp == "C":
        FORCE_N_GEN = 37
        print(f"实验 C: clear_kv + pp + tg(强制{FORCE_N_GEN}token) {n_iters} 次")
        for i in range(n_iters):
            clear_kv()
            logits = embd_decode(batch, prompt_embds, n_past=0)
            n_past = len(prompt_embds)
            for step in range(FORCE_N_GEN):
                next_tok = int(np.argmax(logits))
                next_embd = embd_matrix[next_tok:next_tok + 1]
                logits = embd_decode(batch, next_embd, n_past=n_past)
                n_past += 1
            if (i + 1) % 5 == 0:
                print(f"  iter {i+1}/{n_iters}: clear+pp+tg ok, n_gen={FORCE_N_GEN}")

    elif exp == "D":
        print(f"实验 D: pp + tg 不 clear {n_iters} 次（用大 n_ctx 追加）")
        n_past = 0
        for i in range(n_iters):
            if n_past + len(prompt_embds) + 128 > 3900:
                clear_kv()
                n_past = 0
                print(f"  iter {i+1}: KV cache 满，clear+reset（这不是崩溃 clear）")
            logits = embd_decode(batch, prompt_embds, n_past=n_past)
            n_past += len(prompt_embds)
            for step in range(128):
                next_tok = int(np.argmax(logits))
                if next_tok in EOT_IDS:
                    break
                next_embd = embd_matrix[next_tok:next_tok + 1]
                logits = embd_decode(batch, next_embd, n_past=n_past)
                n_past += 1
                if n_past >= 3900:
                    break
            if (i + 1) % 5 == 0:
                print(f"  iter {i+1}/{n_iters}: pp+tg ok, n_past={n_past}")

    print(f"实验 {exp}: 全部 {n_iters} 次迭代完成，未崩溃")


if __name__ == "__main__":
    main()