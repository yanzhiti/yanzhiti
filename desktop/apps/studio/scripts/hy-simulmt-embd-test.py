"""
验证 llama-cpp-python 的 embd 注入：用 embedding 模式推理，对比 token 模式输出是否一致。
通过 gguf reader 从 GGUF 读取 token_embd.weight 并 dequantize 获取 token embedding。
"""
import ctypes, os, time
import numpy as np
import gguf
from llama_cpp import Llama, llama_cpp
from llama_cpp._internals import LlamaBatch

HOME = os.path.expanduser("~")
GGUF = os.path.normpath(os.path.join(
    HOME, ".lmstudio", "models", "tencent", "Hy-SimulMT-30B-A3B-Interleave-GGUF",
    "Hy-SimulMT-30B-A3B-Interleave-Q4_K_M-text-only.gguf",
))


def load_token_embd_matrix(gguf_path):
    r = gguf.GGUFReader(gguf_path, mode="r")
    for t in r.tensors:
        nm = t.name.decode() if isinstance(t.name, bytes) else t.name
        if nm == "token_embd.weight":
            return gguf.dequantize(t.data, t.tensor_type)
    raise RuntimeError("token_embd.weight not found")


def eval_with_embd(llm, embd_batch, embeddings, n_past=0):
    batch = embd_batch.batch
    n = len(embeddings)
    n_embd = embeddings.shape[1]
    batch.n_tokens = n
    for i in range(n):
        batch.pos[i] = n_past + i
        batch.seq_id[i][0] = 0
        batch.n_seq_id[i] = 1
        batch.logits[i] = False
    batch.logits[n - 1] = True
    embd_flat = np.ascontiguousarray(embeddings.reshape(-1), dtype=np.float32)
    for i in range(len(embd_flat)):
        batch.embd[i] = float(embd_flat[i])
    ret = llama_cpp.llama_decode(llm._ctx.ctx, batch)
    if ret != 0:
        raise RuntimeError(f"llama_decode returned {ret}")
    logits_ptr = llm._ctx.get_logits()
    n_vocab = llm._n_vocab
    return np.ctypeslib.as_array(logits_ptr, shape=(n_vocab,)).copy()


def main():
    print("1. 加载 GGUF text-only...")
    t0 = time.time()
    llm = Llama(model_path=GGUF, n_ctx=512, n_batch=512, verbose=False,
                n_gpu_layers=0, logits_all=True)
    print(f"  加载 {time.time()-t0:.1f}s, vocab={llm._n_vocab}, embd={llm.n_embd()}")

    print("\n2. 读取 token_embd 矩阵...")
    t0 = time.time()
    embd_matrix = load_token_embd_matrix(GGUF)
    print(f"  {embd_matrix.shape}, {time.time()-t0:.1f}s, range=[{embd_matrix.min():.4f},{embd_matrix.max():.4f}]")

    test_text = "Translate to English. 你好"
    print(f"\n3. tokenize '{test_text}'...")
    tokens = llm.tokenize(test_text.encode("utf-8"), add_bos=True, special=True)
    print(f"  {len(tokens)} tokens: {list(tokens)}")

    print("\n4. 正常 token 模式 eval...")
    llm.reset()
    llm.eval(tokens)
    logits_a = np.ctypeslib.as_array(
        llm._ctx.get_logits(), shape=(llm._n_vocab,)
    ).copy()
    top5_a = np.argsort(logits_a)[-5:][::-1]
    print(f"  logits A: top5={top5_a}, values={logits_a[top5_a]}")

    print("\n5. 获取 token embeddings (从 embd 矩阵 lookup)...")
    token_embs = np.array([embd_matrix[tid] for tid in tokens], dtype=np.float32)
    print(f"  token_embs: {token_embs.shape}, range=[{token_embs.min():.4f},{token_embs.max():.4f}]")

    print("\n6. embd 模式 eval...")
    mem = llama_cpp.llama_get_memory(llm._ctx.ctx)
    if mem:
        llama_cpp.llama_memory_clear(mem, True)
    n_embd = llm.n_embd()
    embd_batch = LlamaBatch(n_tokens=512, embd=512 * n_embd, n_seq_max=512, verbose=False)
    logits_b = eval_with_embd(llm, embd_batch, token_embs, n_past=0)
    top5_b = np.argsort(logits_b)[-5:][::-1]
    print(f"  logits B: top5={top5_b}, values={logits_b[top5_b]}")

    print("\n7. 对比...")
    diff = np.abs(logits_a - logits_b)
    print(f"  max diff: {diff.max():.6f}")
    print(f"  mean diff: {diff.mean():.6f}")
    top10_a = set(np.argsort(logits_a)[-10:][::-1])
    top10_b = set(np.argsort(logits_b)[-10:][::-1])
    overlap = len(top10_a & top10_b)
    print(f"  top10 overlap: {overlap}/10")
    if diff.max() < 0.5:
        print("\n✅ embd 注入可行！logits 基本一致。")
    elif overlap >= 8:
        print(f"\n✅ embd 注入可用。top token overlap={overlap}/10 (max diff={diff.max():.4f})")
    else:
        print(f"\n⚠️ logits 差异较大 (max={diff.max():.4f}, overlap={overlap}/10)")


if __name__ == "__main__":
    main()