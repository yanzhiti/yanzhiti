"""语言识别模型测试"""

import json
import os
import sys
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from train_lang_detect_model import extract_features, count_chinese, count_english


def test_pure_chinese():
    texts = [
        "今天天气很好，我们去公园散步吧。",
        "好的，我现在就用中文回答您的问题。",
        "测试已经全部通过了，可以合并到主分支。",
        "好的",
        "是的，没错",
    ]
    model = load_model()
    for text in texts:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == 1, f"纯中文应判中文: '{text}'"
    print("✓ test_pure_chinese")


def test_pure_english():
    texts = [
        "The weather is nice today.",
        "OK, I will now answer in English.",
        "Hello, how are you?",
        "OK",
        "Yes, exactly",
    ]
    model = load_model()
    for text in texts:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == 0, f"纯英文应判非中文: '{text}'"
    print("✓ test_pure_english")


def test_mixed_chinese_dominant():
    texts = [
        "OK 我现在用中文回答您的问题。",
        "好的，the result is good 所以我们继续。",
        "是的，test passed 了，可以合并。",
        "这个 bug 已经 fix 了，请 verify 一下。",
    ]
    model = load_model()
    for text in texts:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == 1, f"中文为主应判中文: '{text}'"
    print("✓ test_mixed_chinese_dominant")


def test_mixed_english_dominant():
    texts = [
        "OK I will now answer in English.",
        "Sure, 结果 is good so we continue.",
        "Hello, 我需要 help with something.",
    ]
    model = load_model()
    for text in texts:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == 0, f"英文为主应判非中文: '{text}'"
    print("✓ test_mixed_english_dominant")


def test_original_regex_false_positives():
    """原正则误判的用例（前20字符含拉丁字母→误判非中文）"""
    model = load_model()
    cases = [
        ("OK 我现在用中文回答您的问题。", 1),
        ("好的，the result is good 所以我们继续。", 1),
        ("是的，test passed 了，可以合并。", 1),
    ]
    for text, expected in cases:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == expected, f"原正则误判用例: '{text}'"
    print("✓ test_original_regex_false_positives")


def test_empty_and_edge():
    model = load_model()
    cases = [
        ("", 0),
        ("   ", 0),
        ("12345", 0),
        ("。。。", 0),
    ]
    for text, expected in cases:
        feats = extract_features(text)
        score = np.dot(model["weights"], feats) + model["bias"]
        pred = 1 if score > 0 else 0
        assert pred == expected, f"边界用例: '{text}'"
    print("✓ test_empty_and_edge")


def load_model():
    path = os.path.join(os.path.dirname(__file__), "lang_detect_model.json")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def main():
    print("=" * 60)
    print("语言识别模型测试")
    print("=" * 60)
    test_pure_chinese()
    test_pure_english()
    test_mixed_chinese_dominant()
    test_mixed_english_dominant()
    test_original_regex_false_positives()
    test_empty_and_edge()
    print(f"\n全部通过 ✓")


if __name__ == "__main__":
    main()