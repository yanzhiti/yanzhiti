"""静音检测模型的 Python 端推理与测试。

验证导出的 silence_model.json 权重能正确复现训练时的预测，
确保 Bun 端用同一份权重能得到一致结果。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
SAMPLE_RATE = 16000


def load_model(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def compute_features(pcm: np.ndarray) -> np.ndarray:
    x = pcm.astype(np.float32) / 32768.0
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


def predict_silence(pcm: np.ndarray, model: dict) -> tuple[int, float]:
    if len(pcm) == 0:
        return 1, 1.0
    feats = compute_features(pcm)
    weights = np.array(model["weights"], dtype=np.float32)
    bias = float(model["bias"])
    z = float(np.dot(feats, weights) + bias)
    prob = 1.0 / (1.0 + math.exp(-z))
    return (1 if prob >= 0.5 else 0), prob


def _gen_silence(n: int, rng: np.random.Generator) -> np.ndarray:
    amp = rng.uniform(0.0, 0.003)
    return (np.clip(rng.normal(0, amp, n), -1, 1) * 32767).astype(np.int16)


def _gen_speech(n: int, rng: np.random.Generator) -> np.ndarray:
    t = np.linspace(0, n / SAMPLE_RATE, n, endpoint=False)
    sig = np.zeros(n)
    for _ in range(rng.integers(3, 10)):
        f0 = rng.uniform(100, 250)
        amp = rng.uniform(0.1, 0.3)
        start = int(rng.uniform(0, 0.8) * n)
        dur = int(rng.uniform(0.05, 0.2) * n)
        end = min(start + dur, n)
        seg_len = end - start
        if seg_len <= 0:
            continue
        seg_t = np.arange(seg_len) / SAMPLE_RATE
        sig[start:end] += amp * np.hanning(seg_len) * np.sin(2 * math.pi * f0 * seg_t)
    noise = rng.normal(0, 0.01, n)
    return (np.clip(sig + noise, -1, 1) * 32767).astype(np.int16)


def test_model_loads() -> None:
    model = load_model(HERE / "silence_model.json")
    assert model["model_type"] == "logistic_regression"
    assert len(model["weights"]) == 5
    assert model["feature_names"] == ["rms", "zcr", "spectral_flatness", "energy_variance", "crest_factor"]


def test_silence_detected() -> None:
    model = load_model(HERE / "silence_model.json")
    rng = np.random.default_rng(123)
    correct = 0
    for _ in range(50):
        n = SAMPLE_RATE * 2
        pcm = _gen_silence(n, rng)
        label, _ = predict_silence(pcm, model)
        if label == 1:
            correct += 1
    assert correct >= 48, f"静音识别率 {correct}/50 应 >= 48"


def test_speech_not_silence() -> None:
    model = load_model(HERE / "silence_model.json")
    rng = np.random.default_rng(456)
    correct = 0
    for _ in range(50):
        n = SAMPLE_RATE * 2
        pcm = _gen_speech(n, rng)
        label, _ = predict_silence(pcm, model)
        if label == 0:
            correct += 1
    assert correct >= 48, f"语音识别率 {correct}/50 应 >= 48"


def test_empty_pcm_is_silence() -> None:
    model = load_model(HERE / "silence_model.json")
    label, prob = predict_silence(np.array([], dtype=np.int16), model)
    assert label == 1, "空 PCM 应判为静音"


def test_short_pcm_does_not_crash() -> None:
    model = load_model(HERE / "silence_model.json")
    pcm = np.array([100, -200, 300], dtype=np.int16)
    label, _ = predict_silence(pcm, model)
    assert label in (0, 1)