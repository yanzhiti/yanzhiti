"""whisper 幻觉分类器 Python 端推理与测试。"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent


def _is_alpha_num(c: str) -> bool:
    return c.isalnum() and not unicodedata.category(c).startswith("P")


def _is_punct(c: str) -> bool:
    return unicodedata.category(c).startswith("P")


def extract_features(text: str) -> np.ndarray:
    t = text.strip()
    n = len(t)
    feats = np.zeros(12, dtype=np.float32)
    if n == 0:
        return feats
    alpha_num_len = sum(1 for c in t if _is_alpha_num(c))
    feats[0] = float(n)
    feats[1] = alpha_num_len / n
    feats[2] = 1.0 if re.search(r"字幕|製作|制作|貝[爾尔]|你說得對|你说的对|好的[，,?\s]*我[是会]", t) else 0.0
    feats[3] = 1.0 if re.search(r"thank.*watch|please.*sub|so\.?\s*thank|thanks.*watch", t, re.I) else 0.0
    feats[4] = 1.0 if re.search(r"\[\s*(?:blank|musc|music|silence|no\s*speech|side)\s*|\[no_speech", t, re.I) else 0.0
    feats[5] = 1.0 if re.search(r"\(\s*(?:upbeat|music|foreign|language|speaking)", t, re.I) else 0.0
    feats[6] = 1.0 if re.search(r"i'?m\s*sorry|the\s*following|sorry\s*,?\s*but", t, re.I) else 0.0
    lines = [l.strip() for l in t.split("\n") if l.strip()]
    line_count = len(lines)
    if line_count > 0:
        unique = len(set(lines))
        feats[10] = unique / line_count
        if line_count >= 2:
            from collections import Counter
            counts = Counter(lines)
            repeat = sum(c - 1 for c in counts.values() if c > 1)
            feats[7] = repeat / line_count
    else:
        feats[10] = 1.0
    feats[9] = float(line_count)
    brackets = re.findall(r"[\[\(][^\]\)]*[\]\)]", t)
    feats[8] = sum(len(b) for b in brackets) / n if brackets else 0.0
    return feats


def load_model(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def predict_hallucination(text: str, model: dict) -> tuple[int, float]:
    t = text.strip()
    if not t:
        return 1, 1.0
    feats = extract_features(text)
    weights = np.array(model["weights"], dtype=np.float32)
    bias = float(model["bias"])
    z = float(np.dot(feats, weights) + bias)
    prob = 1.0 / (1.0 + __import__("math").exp(-z))
    return (1 if prob >= 0.5 else 0), prob


HALLUCINATIONS = [
    "字幕制作", "字幕製作", "Thank you for watching", "Please subscribe",
    "[BLANK_AUDIO]", "[MUSIC]", "[silence]", "(upbeat music)",
    "I'm sorry, but", "The following is", "你说的对", "好的，我是",
    "so thank you", "字幕组製作", "thanks for watching guys",
    "[music playing]", "[ Silence ]", "I am sorry but",
    "the following content is", "好的 我是", "please sub and like",
    "字幕制作\n字幕制作\n字幕制作", "[BLANK_AUDIO]\n[BLANK_AUDIO]",
]

NORMALS = [
    "你好，今天天气真好", "Hello, how are you today?",
    "我想订一张去北京的机票", "会议将在下午三点开始",
    "The meeting will start at 3 PM", "请把这份文件翻译成英文",
    "这个算法的时间复杂度是 O(n log n)", "如果你有任何问题，请随时联系我",
    "I'm sorry to hear that, please take care",
    "The following steps are needed to complete the setup",
    "Thank you for your help, I really appreciate it",
    "好的，我明白了，马上处理", "你说得对，我们应该这样做",
]


def test_model_loads() -> None:
    m = load_model(HERE / "hallucination_model.json")
    assert m["model_type"] == "logistic_regression"
    assert len(m["weights"]) == 12


def test_hallucinations_detected() -> None:
    model = load_model(HERE / "hallucination_model.json")
    correct = 0
    for t in HALLUCINATIONS:
        label, _ = predict_hallucination(t, model)
        if label == 1:
            correct += 1
    assert correct >= len(HALLUCINATIONS) - 2, f"幻觉识别 {correct}/{len(HALLUCINATIONS)}"


def test_normals_not_flagged() -> None:
    model = load_model(HERE / "hallucination_model.json")
    fp = 0
    for t in NORMALS:
        label, _ = predict_hallucination(t, model)
        if label == 1:
            fp += 1
    assert fp <= 2, f"正常误报 {fp}/{len(NORMALS)}"


def test_empty_is_hallucination() -> None:
    model = load_model(HERE / "hallucination_model.json")
    label, _ = predict_hallucination("", model)
    assert label == 1


def test_probability_in_range() -> None:
    model = load_model(HERE / "hallucination_model.json")
    for t in HALLUCINATIONS[:5] + NORMALS[:5]:
        _, prob = predict_hallucination(t, model)
        assert 0 <= prob <= 1