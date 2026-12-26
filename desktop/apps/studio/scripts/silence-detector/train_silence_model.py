"""静音/语音分类小模型训练。

解决 YANZHITI DESK 同传系统 simul-interpret.ts 的真实问题：
当前用单一 SILENCE_RMS_THRESHOLD=0.01 硬阈值判断静音，准确率不足，
whisper.cpp 对低 RMS 音频仍会产生重复短语幻觉。

本脚本：
1. 合成 16kHz PCM16 音频样本（静音/语音/边界噪声/含语音静音段）
2. 提取 5 个音频特征：rms, zcr, spectral_flatness, energy_variance, crest_factor
3. 训练逻辑回归分类器
4. 与单一 RMS 阈值基线对比准确率
5. 导出模型权重为 JSON，供 Bun 端推理使用
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix

SAMPLE_RATE = 16000
RNG = np.random.default_rng(42)


@dataclass
class Sample:
    pcm: np.ndarray
    label: int
    desc: str


def _to_pcm16(samples: np.ndarray) -> np.ndarray:
    samples = np.clip(samples, -1.0, 1.0)
    return (samples * 32767).astype(np.int16)


def gen_silence(n_samples: int) -> np.ndarray:
    noise_amp = RNG.uniform(0.0, 0.003)
    return _to_pcm16(RNG.normal(0, noise_amp, n_samples))


def gen_low_noise(n_samples: int) -> np.ndarray:
    noise_amp = RNG.uniform(0.005, 0.02)
    return _to_pcm16(RNG.normal(0, noise_amp, n_samples))


def gen_speech(n_samples: int) -> np.ndarray:
    n_syllables = RNG.integers(3, 12)
    t = np.linspace(0, n_samples / SAMPLE_RATE, n_samples, endpoint=False)
    sig = np.zeros(n_samples)
    for _ in range(n_syllables):
        f0 = RNG.uniform(90, 280)
        amp = RNG.uniform(0.05, 0.4)
        start = RNG.uniform(0, 0.8) * n_samples
        dur = RNG.uniform(0.05, 0.25) * n_samples
        end = min(int(start + dur), n_samples)
        seg_len = end - int(start)
        if seg_len <= 0:
            continue
        seg_t = np.arange(seg_len) / SAMPLE_RATE
        envelope = np.hanning(seg_len)
        sig[int(start):end] += amp * envelope * np.sin(2 * math.pi * f0 * seg_t)
    noise = RNG.normal(0, RNG.uniform(0.005, 0.03), n_samples)
    return _to_pcm16(sig + noise)


def gen_faint_speech(n_samples: int) -> np.ndarray:
    speech = gen_speech(n_samples).astype(np.float32) / 32767
    speech *= RNG.uniform(0.05, 0.15)
    noise = RNG.normal(0, RNG.uniform(0.002, 0.008), n_samples)
    return _to_pcm16(speech + noise)


def gen_speech_with_silence(n_samples: int) -> np.ndarray:
    speech_len = int(n_samples * RNG.uniform(0.3, 0.7))
    speech = gen_speech(speech_len)
    silence = gen_silence(n_samples - speech_len)
    if RNG.random() < 0.5:
        return np.concatenate([speech, silence])
    return np.concatenate([silence, speech])


def build_dataset() -> list[Sample]:
    samples: list[Sample] = []
    durations = [0.5, 1.0, 2.0, 3.0, 5.0, 8.0]

    for dur in durations:
        n = int(SAMPLE_RATE * dur)
        for _ in range(80):
            samples.append(Sample(gen_silence(n), 1, "silence"))
        for _ in range(80):
            samples.append(Sample(gen_low_noise(n), 1, "low_noise"))
        for _ in range(120):
            samples.append(Sample(gen_speech(n), 0, "speech"))
        for _ in range(60):
            samples.append(Sample(gen_faint_speech(n), 0, "faint_speech"))
        for _ in range(40):
            samples.append(Sample(gen_speech_with_silence(n), 0, "mixed"))

    return samples


def pcm16_normalize(pcm: np.ndarray) -> np.ndarray:
    return pcm.astype(np.float32) / 32768.0


def compute_features(pcm: np.ndarray) -> np.ndarray:
    x = pcm16_normalize(pcm)
    n = len(x)
    if n == 0:
        return np.zeros(5)

    rms = float(np.sqrt(np.mean(x * x)))
    signs = np.sign(x)
    zcr = float(np.sum(np.abs(np.diff(signs)) > 0) / (2 * n))

    frame = 512
    if n >= frame:
        n_frames = n // frame
        frames = x[: n_frames * frame].reshape(n_frames, frame)
        win = np.hanning(frame)
        fft = np.fft.rfft(frames * win, axis=1)
        mag = np.abs(fft) + 1e-10
        flatness = float(np.mean(np.exp(np.mean(np.log(mag), axis=1)) / np.mean(mag, axis=1)))
        energy = np.sum(frames * frames, axis=1) / frame
        energy_variance = float(np.var(energy))
    else:
        flatness = 1.0
        energy_variance = 0.0

    peak = float(np.max(np.abs(x))) + 1e-10
    crest_factor = float(peak / (rms + 1e-10))

    return np.array([rms, zcr, flatness, energy_variance, crest_factor], dtype=np.float32)


def main() -> None:
    print("=== 静音/语音分类小模型训练 ===")
    print("生成合成数据集...")
    samples = build_dataset()
    print(f"  样本数: {len(samples)} (静音={sum(s.label for s in samples)}, 语音={sum(1 - s.label for s in samples)})")

    X = np.stack([compute_features(s.pcm) for s in samples])
    y = np.array([s.label for s in samples])

    feature_names = ["rms", "zcr", "spectral_flatness", "energy_variance", "crest_factor"]
    print(f"\n特征: {feature_names}")

    n = len(samples)
    perm = RNG.permutation(n)
    split = int(n * 0.8)
    train_idx, test_idx = perm[:split], perm[split:]
    X_train, y_train = X[train_idx], y[train_idx]
    X_test, y_test = X[test_idx], y[test_idx]
    print(f"训练集: {len(train_idx)}, 测试集: {len(test_idx)}")

    print("\n--- 基线: 单一 RMS 阈值=0.01 ---")
    rms_pred = (X_test[:, 0] < 0.01).astype(int)
    baseline_acc = float(np.mean(rms_pred == y_test))
    print(f"基线准确率: {baseline_acc:.4f}")
    print(classification_report(y_test, rms_pred, target_names=["speech", "silence"], zero_division=0))

    print("--- 训练逻辑回归 ---")
    model = LogisticRegression(max_iter=2000, C=1.0, solver="lbfgs")
    model.fit(X_train, y_train)
    train_acc = model.score(X_train, y_train)
    test_acc = model.score(X_test, y_test)
    print(f"训练准确率: {train_acc:.4f}")
    print(f"测试准确率: {test_acc:.4f}")
    y_pred = model.predict(X_test)
    print(classification_report(y_test, y_pred, target_names=["speech", "silence"]))
    print("混淆矩阵 (行=真实, 列=预测, 0=speech 1=silence):")
    print(confusion_matrix(y_test, y_pred))

    print("\n--- 模型系数 ---")
    print(f"截距 (bias): {model.intercept_[0]:.6f}")
    for name, coef in zip(feature_names, model.coef_[0]):
        print(f"  {name}: {coef:.6f}")

    export = {
        "model_type": "logistic_regression",
        "feature_names": feature_names,
        "feature_order": feature_names,
        "weights": [float(c) for c in model.coef_[0]],
        "bias": float(model.intercept_[0]),
        "sample_rate": SAMPLE_RATE,
        "frame_size": 512,
        "metrics": {
            "train_accuracy": train_acc,
            "test_accuracy": test_acc,
            "baseline_rms_accuracy": baseline_acc,
            "baseline_threshold": 0.01,
            "n_train": len(train_idx),
            "n_test": len(test_idx),
        },
        "description": "静音/语音分类: 1=静音(跳过whisper), 0=语音(送whisper转写)",
    }
    out_path = "silence_model.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(export, f, indent=2, ensure_ascii=False)
    print(f"\n模型已导出: {out_path}")
    print(f"提升: {(test_acc - baseline_acc) * 100:.2f} 个百分点 (基线 {baseline_acc:.4f} → 模型 {test_acc:.4f})")


if __name__ == "__main__":
    main()