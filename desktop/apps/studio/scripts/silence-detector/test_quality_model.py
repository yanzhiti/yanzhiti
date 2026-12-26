"""翻译质量评估 Python 端推理与测试。"""
from __future__ import annotations
import json, re, math, unicodedata
from collections import Counter
from pathlib import Path
import numpy as np

HERE = Path(__file__).parent


def _is_cjk(c: str) -> bool:
    return "\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf"


def _digits(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _puncts(text: str) -> set[str]:
    return {c for c in text if unicodedata.category(c).startswith("P")}


def extract_features(source: str, target: str) -> np.ndarray:
    s, t = source.strip(), target.strip()
    sn, tn = len(s), len(t)
    feats = np.zeros(8, dtype=np.float32)
    if sn == 0 or tn == 0:
        return feats
    feats[0] = tn / sn
    s_d = _digits(s)
    feats[1] = (sum(1 for d in s_d if d in _digits(t)) / len(s_d)) if s_d else 1.0
    s_p = _puncts(s)
    feats[2] = (sum(1 for p in s_p if p in _puncts(t)) / len(s_p)) if s_p else 1.0
    s_cjk = sum(1 for c in s if _is_cjk(c))
    t_cjk = sum(1 for c in t if _is_cjk(c))
    sr, tr = s_cjk / sn, t_cjk / tn
    feats[5], feats[6], feats[7] = sr, tr, abs(sr - tr)
    feats[3] = 1.0 if (sr > 0.3 and tr > 0.2) or (sr < 0.1 and tr > 0.15) else 0.0
    words = t.split()
    if len(words) >= 3:
        counts = Counter(words)
        feats[4] = sum(c - 1 for c in counts.values() if c > 1) / len(words)
    elif tn >= 4:
        grams = [t[i:i+2] for i in range(tn - 1)]
        counts = Counter(grams)
        feats[4] = sum(c - 1 for c in counts.values() if c > 1) / len(grams)
    return feats


def load_model(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def predict_quality(source: str, target: str, model: dict) -> tuple[int, float]:
    s, t = source.strip(), target.strip()
    if not s or not t:
        return 1, 1.0
    feats = extract_features(source, target)
    w = np.array(model["weights"], dtype=np.float32)
    z = float(np.dot(feats, w) + model["bias"])
    prob = 1.0 / (1.0 + math.exp(-z))
    return (1 if prob >= 0.5 else 0), prob


NORMAL_PAIRS = [
    ("你好世界", "Hello world"), ("项目预算是50万元", "The project budget is 500,000 yuan"),
    ("Hello how are you", "你好，你好吗"), ("这个算法的时间复杂度是 O(n log n)", "The time complexity is O(n log n)"),
]
BAD_PAIRS = [
    ("你好世界", "Hello world Hello world Hello world"), ("项目预算是50万元", "The project budget is yuan"),
    ("Hello how are you", "你好你好你好你好"), ("会议将在下午三点开始", "The meeting will start at 3 PM " * 3),
]


def test_model_loads() -> None:
    m = load_model(HERE / "quality_model.json")
    assert m["model_type"] == "logistic_regression"
    assert len(m["weights"]) == 8


def test_normal_not_flagged() -> None:
    model = load_model(HERE / "quality_model.json")
    fp = sum(1 for s, t in NORMAL_PAIRS if predict_quality(s, t, model)[0] == 1)
    assert fp <= 1, f"正常误报 {fp}/{len(NORMAL_PAIRS)}"


def test_bad_detected() -> None:
    model = load_model(HERE / "quality_model.json")
    correct = sum(1 for s, t in BAD_PAIRS if predict_quality(s, t, model)[0] == 1)
    assert correct >= len(BAD_PAIRS) - 1, f"质量差识别 {correct}/{len(BAD_PAIRS)}"


def test_empty_is_poor() -> None:
    model = load_model(HERE / "quality_model.json")
    assert predict_quality("", "x", model)[0] == 1
    assert predict_quality("x", "", model)[0] == 1