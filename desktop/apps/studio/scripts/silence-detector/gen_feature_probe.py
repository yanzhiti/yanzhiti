"""生成固定 PCM 样本保存为文件，供 Bun 端对比特征数值。"""
import json
import math
import numpy as np

SAMPLE_RATE = 16000
RNG = np.random.default_rng(7)


def compute_features(pcm: np.ndarray) -> dict:
    x = pcm.astype(np.float32) / 32768.0
    n = len(x)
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
    return {
        "rms": rms,
        "zcr": zcr,
        "spectral_flatness": flatness,
        "energy_variance": energy_variance,
        "crest_factor": crest_factor,
    }


def gen_speech(n: int) -> np.ndarray:
    t = np.linspace(0, n / SAMPLE_RATE, n, endpoint=False)
    sig = np.zeros(n)
    for _ in range(RNG.integers(3, 10)):
        f0 = RNG.uniform(100, 250)
        amp = RNG.uniform(0.1, 0.3)
        start = int(RNG.uniform(0, 0.8) * n)
        dur = int(RNG.uniform(0.05, 0.2) * n)
        end = min(start + dur, n)
        seg_len = end - start
        if seg_len <= 0:
            continue
        seg_t = np.arange(seg_len) / SAMPLE_RATE
        sig[start:end] += amp * np.hanning(seg_len) * np.sin(2 * math.pi * f0 * seg_t)
    noise = RNG.normal(0, 0.01, n)
    return (np.clip(sig + noise, -1, 1) * 32767).astype(np.int16)


def main() -> None:
    samples = []
    for i in range(3):
        n = SAMPLE_RATE * 2
        pcm = gen_speech(n)
        feats = compute_features(pcm)
        samples.append({
            "id": i,
            "pcm_bytes": pcm.tobytes().hex(),
            "features": feats,
        })
    with open("feature_probe.json", "w", encoding="utf-8") as f:
        json.dump(samples, f, indent=2)
    for s in samples:
        print(f"sample {s['id']}: {s['features']}")


if __name__ == "__main__":
    main()