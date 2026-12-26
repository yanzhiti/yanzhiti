"""
推理服务器错误回退分类模型 — 逻辑回归（10特征）

替代 server-manager.ts:240-254 的 8 组正则：
  不可回退 = 环境问题（端口占用/引擎未装/未配置模型）
  可回退 = 模型问题（架构不支持/超时/OOM/权重损坏/进程崩溃）

小模型优势：
- 处理正则重叠的边缘情况（如同时含 "port" 和 "memory"）
- 学习关键词组合的权重，而非硬匹配
- 可扩展新特征（错误长度、关键词密度等）
"""

import json
import re
import random
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold

random.seed(42)
np.random.seed(42)


def extract_features(error: str) -> list:
    e = error.lower()
    return [
        1.0 if re.search(r"address already in use|port.*in use|in use.*port|端口.*占用|已被占用|eaddrinuse", e) else 0.0,
        1.0 if re.search(r"no such file|command not found|binary not|未安装|not installed|enoent|cannot find|cannot find the file", e) else 0.0,
        1.0 if re.search(r"no model configured", e) else 0.0,
        1.0 if re.search(r"architecture|unsupported|unknown model|not supported", e) else 0.0,
        1.0 if re.search(r"timeout|timed out", e) else 0.0,
        1.0 if re.search(r"out of memory|oom|cannot allocate|cuda error", e) else 0.0,
        1.0 if re.search(r"invalid|corrupt|unexpected|mismatch|weight|tensor", e) else 0.0,
        1.0 if re.search(r"exited with code|crashed|killed|signal", e) else 0.0,
        1.0 if "memory" in e else 0.0,
        min(len(e), 500) / 500.0,
    ]


PORT_ERRORS = [
    "Error: address already in use (EADDRINUSE)",
    "Error: bind() failed: Address already in use",
    "Error: listen EADDRINUSE: address already in use :::8080",
    "Error: Port 8080 is already in use by another process",
    "Error: Failed to bind port 11434: Address already in use",
    "Error: listen EADDRINUSE: address already in use :::3000",
    "Error: bind() to 0.0.0.0:8080 failed: Address already in use",
    "Error: Port 5000 is in use, please use a different port",
    "Error: Cannot bind to port 8080, it is already in use",
    "Error: EADDRINUSE: address already in use 0.0.0.0:8080",
    "Error: 端口 8080 已被占用",
    "Error: listen tcp 0.0.0.0:8080: bind: address already in use",
    "Error: Failed to start server: port 11434 is in use",
    "Error: Cannot start: Address already in use on port 8080",
    "Error: EADDRINUSE: Address already in use :::1234",
]

NOT_INSTALLED_ERRORS = [
    "Error: No such file or directory: 'llama-server'",
    "Error: command not found: llama-server",
    "Error: llama-server: command not found",
    "Error: binary not found at /usr/local/bin/llama-server",
    "Error: 未安装 llama.cpp，请先安装",
    "Error: ggml-metal: not installed on this system",
    "Error: /usr/local/bin/vllm: No such file or directory",
    "Error: exec: 'sglang': command not found in $PATH",
    "Error: Cannot find module 'llama-server'",
    "Error: mlx_lm: command not found, please install with pip",
    "Error: The system cannot find the file specified: llama-server.exe",
    "Error: bash: llama-server: command not found",
    "Error: binary not found: /opt/llama.cpp/build/bin/llama-server",
    "Error: 未安装推理引擎，请运行 yanzhiti install",
    "Error: spawn llama-server ENOENT",
]

NO_MODEL_ERRORS = [
    "Error: No model configured, please set a model first",
    "Error: no model configured for this runtime",
    "Error: No model configured. Use --model to specify a model.",
    "Error: no model configured, cannot start server",
    "Error: No model configured in settings",
    "Error: no model configured, please select a model",
    "Error: No model configured for engine 'llama.cpp'",
    "Error: no model configured, runtime cannot start",
    "Error: No model configured, please add a model first",
    "Error: no model configured, no default model set",
]

ARCH_ERRORS = [
    "Error: Model architecture 'Gemma2' is not supported by this build",
    "Error: unsupported model architecture: Qwen2ForCausalLM",
    "Error: Unknown model architecture: 'StarCoder2ForCausalLM'",
    "Error: model architecture not supported: CommandRForCausalLM",
    "Error: This model format is not supported by the current build",
    "Error: unsupported tensor type: Q4_K_M for this architecture",
    "Error: Architecture 'Phi3ForCausalLM' not supported",
    "Error: Unknown model type: 'GemmaForCausalLM', cannot load",
    "Error: not supported: model uses architecture 'JambaForCausalLM'",
    "Error: Unsupported architecture: 'CohereForCausalLM'",
    "Error: model architecture 'ArcticForCausalLM' is not supported",
    "Error: Unknown model architecture: 'NVLMForCausalLM'",
    "Error: This architecture is not supported: 'DeepSeekV2ForCausalLM'",
    "Error: unsupported: model architecture 'OLMoForCausalLM'",
    "Error: not supported: architecture 'Qwen2MoeForCausalLM'",
]

TIMEOUT_ERRORS = [
    "Error: timeout while waiting for model to load (30s exceeded)",
    "Error: Timed out waiting for server to be ready",
    "Error: request timed out after 60000ms",
    "Error: timeout: model failed to start within 180s",
    "Error: Connection timed out while loading model",
    "Error: timeout: server did not respond within 30s",
    "Error: Timed out: health check failed after 60s",
    "Error: timeout waiting for inference server startup",
    "Error: Operation timed out: model loading took too long",
    "Error: timeout: server startup exceeded 120s limit",
    "Error: Timed out while downloading model weights",
    "Error: timeout: model server failed to become ready",
    "Error: Connection timed out after 180s",
    "Error: timeout: GPU initialization timed out",
    "Error: Timed out waiting for CUDA initialization",
]

OOM_ERRORS = [
    "Error: out of memory: cannot allocate 8GB for model weights",
    "Error: CUDA error: out of memory",
    "Error: CUDA error: out of memory at line 234",
    "Error: cannot allocate memory for KV cache",
    "Error: out of memory: tried to allocate 4.00GiB",
    "Error: OOM: insufficient GPU memory (need 12GB, have 8GB)",
    "Error: out of memory: Metal buffer allocation failed",
    "Error: cannot allocate: not enough memory for model",
    "Error: CUDA error: out of memory (device 0, total 8GB)",
    "Error: out of memory: failed to allocate 2048MB",
    "Error: oom: GPU memory exhausted during model load",
    "Error: out of memory: cannot allocate buffer for tensors",
    "Error: CUDA out of memory. Tried to allocate 2.00 GiB",
    "Error: out of memory: Vulkan memory allocation failed",
    "Error: cannot allocate: out of memory (need 16GB, free 6GB)",
]

CORRUPT_ERRORS = [
    "Error: invalid model file: magic number mismatch",
    "Error: corrupt model file: tensor data is truncated",
    "Error: unexpected end of file while reading model",
    "Error: tensor mismatch: expected f16, got f32",
    "Error: invalid weight tensor: shape [4096,4096] expected [3072,3072]",
    "Error: corrupt GGUF file: invalid header",
    "Error: unexpected token in model file at offset 0x1234",
    "Error: invalid model: tensor 'token_embd.weight' not found",
    "Error: mismatch: model hash does not match expected hash",
    "Error: corrupt file: unexpected EOF in tensor block",
    "Error: invalid tensor type: expected Q4_K_M, got Q8_0",
    "Error: weight tensor 'blk.0.attn_q.weight' is corrupt",
    "Error: invalid model file: unsupported GGUF version 4",
    "Error: corrupt: model file is incomplete (truncated download)",
    "Error: unexpected: tensor count mismatch (expected 300, got 298)",
]

CRASH_ERRORS = [
    "Error: process exited with code 134 (SIGABRT)",
    "Error: process exited with code 139 (SIGSEGV)",
    "Error: server crashed: segmentation fault",
    "Error: process killed by signal 9 (SIGKILL)",
    "Error: exited with code 1: llama-server crashed",
    "Error: process exited with code 137 (OOM killer)",
    "Error: killed: process was terminated by OS",
    "Error: crashed: fatal error in ggml backend",
    "Error: exited with code 11 (SIGSEGV): stack trace follows",
    "Error: process killed by signal 15 (SIGTERM)",
    "Error: exited with code 134: abort() called",
    "Error: server crashed with SIGSEGV at ggml.c:234",
    "Error: process exited with code 143 (SIGTERM)",
    "Error: killed by signal 6 (SIGABRT)",
    "Error: crashed: uncaught exception in main loop",
]

UNKNOWN_ERRORS = [
    "Error: unknown error occurred",
    "Error: something went wrong",
    "Error: internal server error",
    "Error: failed to start",
    "Error: unknown failure",
    "Error: unexpected error",
    "Error: operation failed",
    "Error: unknown error: code 42",
    "Error: 500 Internal Server Error",
    "Error: an error occurred while starting the server",
    "Error: 未知错误",
    "Error: failed with unknown reason",
    "Error: server failed to start for unknown reasons",
    "Error: unhandled error in startup sequence",
    "Error: unknown: server returned error code 500",
]

MIXED_ERRORS = [
    ("Error: address already in use and out of memory", False),
    ("Error: command not found and timeout", False),
    ("Error: no model configured and architecture not supported", False),
    ("Error: out of memory: port 8080 already in use", False),
    ("Error: timed out: no such file or directory", False),
    ("Error: crashed: out of memory during inference", True),
    ("Error: architecture not supported: corrupt model file", True),
    ("Error: timeout: CUDA error out of memory", True),
    ("Error: invalid weight tensor: exited with code 139", True),
    ("Error: unsupported architecture: process killed by signal 9", True),
    ("Error: timed out and crashed: exited with code 134", True),
    ("Error: out of memory: corrupt tensor data", True),
    ("Error: port 8080 in use: command not found: llama-server", False),
    ("Error: not installed: no model configured", False),
    ("Error: unknown error: memory allocation failed", True),
    ("Error: timeout: weight tensor mismatch", True),
    ("Error: crashed: architecture unsupported", True),
    ("Error: port in use: out of memory: crashed", False),
    ("Error: not installed: architecture not supported", False),
    ("Error: timed out: corrupt model: crashed", True),
]


def generate_dataset():
    X, y, texts = [], [], []

    for err in PORT_ERRORS:
        for variant in [err, err + " [retry 1]", err + " (attempt 2/3)"]:
            X.append(extract_features(variant))
            y.append(0)
            texts.append(variant)

    for err in NOT_INSTALLED_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(0)
            texts.append(variant)

    for err in NO_MODEL_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(0)
            texts.append(variant)

    for err in ARCH_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err in TIMEOUT_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err in OOM_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err in CORRUPT_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err in CRASH_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err in UNKNOWN_ERRORS:
        for variant in [err, err + " [retry 1]", "FATAL: " + err]:
            X.append(extract_features(variant))
            y.append(1)
            texts.append(variant)

    for err, label in MIXED_ERRORS:
        X.append(extract_features(err))
        y.append(label)
        texts.append(err)

    return np.array(X), np.array(y), texts


def main():
    X, y, texts = generate_dataset()

    print(f"数据集: {len(X)} 样本, {X.shape[1]} 特征")
    print(f"  可回退 (1): {sum(y == 1)} ({sum(y == 1) / len(y) * 100:.1f}%)")
    print(f"  不可回退 (0): {sum(y == 0)} ({sum(y == 0) / len(y) * 100:.1f}%)")

    model = LogisticRegression(
        C=1.0, max_iter=2000, solver="lbfgs", random_state=42
    )
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练集准确率: {train_acc * 100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折CV准确率: {cv_scores.mean() * 100:.2f}% ± {cv_scores.std() * 100:.2f}%")

    print("\n特征权重:")
    feat_names = [
        "port_conflict", "not_installed", "no_model", "architecture",
        "timeout", "oom", "corrupt", "crash", "memory_kw", "err_len",
    ]
    for name, w in zip(feat_names, model.coef_[0]):
        print(f"  {name:15s}: {w:+.4f}")
    print(f"  {'bias':15s}: {model.intercept_[0]:+.4f}")

    key_cases = [
        ("address already in use", False),
        ("command not found: llama-server", False),
        ("no model configured", False),
        ("architecture not supported", True),
        ("timeout while loading model", True),
        ("CUDA error: out of memory", True),
        ("corrupt model file", True),
        ("exited with code 139", True),
        ("unknown error occurred", True),
        ("port in use and out of memory", False),
        ("not installed and timeout", False),
        ("crashed and out of memory", True),
        ("architecture and corrupt", True),
        ("timeout and crashed", True),
        ("port in use and crashed", False),
    ]
    print("\n关键用例验证:")
    correct = 0
    for text, expected in key_cases:
        feats = extract_features(text)
        pred = model.predict([feats])[0]
        prob = model.predict_proba([feats])[0][1]
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} [{prob:.3f}] '{text[:50]}' → {pred} (期望 {expected})")
    print(f"  {correct}/{len(key_cases)} 正确")

    output = {
        "weights": model.coef_[0].tolist(),
        "bias": model.intercept_[0].tolist(),
        "feature_names": feat_names,
        "train_accuracy": train_acc,
        "cv_accuracy": cv_scores.mean(),
        "cv_std": cv_scores.std(),
        "n_samples": len(X),
        "n_features": X.shape[1],
    }
    with open("fallback_eligible_model.json", "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n模型已保存到 fallback_eligible_model.json")


if __name__ == "__main__":
    main()