"""断句决策模型测试"""

import json
import os
import sys
import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
from train_split_model import (
    extract_features, should_split_label, starts_with_connector,
    ends_with_conjunction, ALL_PUNCT, SENTENCE_END_CHARS, PAUSE_CHARS,
    CONJUNCTIONS_BEFORE, CONNECTORS_AFTER,
)


def test_connector_detection():
    """测试连接词检测"""
    assert starts_with_connector("好的，但是明天会下雨。", 2)
    assert starts_with_connector("好的，所以我建议。", 2)
    assert starts_with_connector("好的，然后我们继续。", 2)
    assert not starts_with_connector("测试通过了，可以合并。", 5)
    assert starts_with_connector("好的，我明白了。", 2)
    assert not starts_with_connector("这个方案，总体可行。", 4)
    print("✓ test_connector_detection")


def test_conjunction_detection():
    """测试前缀连接词检测"""
    assert ends_with_conjunction("虽然，", 2)
    assert ends_with_conjunction("但是，", 2)
    assert ends_with_conjunction("因此，", 2)
    assert not ends_with_conjunction("今天天气很好，", 6)
    assert ends_with_conjunction("好的但是，", 4)
    print("✓ test_conjunction_detection")


def test_label_consistency():
    """测试标签规则的一致性"""
    texts = [
        "今天天气很好，但是明天会下雨。",
        "好的，请问您还有其他问题吗？",
        "测试已经全部通过了，可以合并到主分支。",
        "好的，我现在就用中文回答您的问题。",
    ]

    for text in texts:
        last_split = 0
        for i, ch in enumerate(text):
            if ch in ALL_PUNCT:
                current_length = i - last_split
                label = should_split_label(text, i, current_length)

                if ch in SENTENCE_END_CHARS:
                    assert label == 1, f"句末标点应断: {text[:i+1]}"

                if label == 1:
                    last_split = i + 1

    print("✓ test_label_consistency")


def test_model_predictions():
    """测试模型预测与标签一致"""
    model_path = os.path.join(os.path.dirname(__file__), "split_model.json")
    with open(model_path, "r", encoding="utf-8") as f:
        model = json.load(f)

    weights = np.array(model["weights"])
    bias = model["bias"]

    test_cases = [
        ("今天天气很好，但是明天会下雨。", 6, 0, "逗号后是'但是'→不断"),
        ("好的，请问您还有其他问题吗？", 2, 0, "逗号后是'请问'→不断"),
        ("测试已经全部通过了，可以合并到主分支。", 9, 1, "逗号后不是连接词→断"),
        ("好的，我现在就用中文回答您的问题。", 2, 0, "逗号后是'我'→不断"),
        ("这个问题可以分为两种情况，一种是单机模式，另一种是集群模式。", 12, 1, "逗号后是'一种'→断"),
        ("请注意，这个操作不可逆。", 2, 0, "短逗号 len<5→不断"),
        ("好的，那我们就先讨论第一个议题。", 2, 0, "逗号后是'那'→不断"),
    ]

    correct = 0
    for text, pos, expected, desc in test_cases:
        current_length = pos
        feats = extract_features(text, pos, current_length)
        score = np.dot(weights, feats) + bias
        pred = 1 if score > 0 else 0
        assert pred == expected, f"预测错误: {desc} (pred={pred}, expected={expected}, score={score:.3f})"
        correct += 1

    print(f"✓ test_model_predictions ({correct}/{len(test_cases)})")


def test_sentence_end_always_split():
    """测试句末标点总是断"""
    texts = [
        "这是一句话。",
        "这是一个问题？",
        "这是一个感叹！",
        "第一项；第二项；",
        "第一行\n第二行",
    ]

    for text in texts:
        last_split = 0
        for i, ch in enumerate(text):
            if ch in ALL_PUNCT:
                current_length = i - last_split
                if ch in SENTENCE_END_CHARS:
                    label = should_split_label(text, i, current_length)
                    assert label == 1, f"句末标点应断: '{ch}' in '{text[:i+1]}'"
                    last_split = i + 1

    print("✓ test_sentence_end_always_split")


def test_unclosed_paren_not_split():
    """测试未闭合括号内不断"""
    text = "这是一个例子（注意，这里有逗号），外面也有逗号。"
    last_split = 0
    for i, ch in enumerate(text):
        if ch in ALL_PUNCT:
            current_length = i - last_split
            label = should_split_label(text, i, current_length)
            if i < 15:
                assert label == 0, f"括号内应不断: pos={i}"
            if label == 1:
                last_split = i + 1

    print("✓ test_unclosed_paren_not_split")


def main():
    print("=" * 60)
    print("断句决策模型测试")
    print("=" * 60)
    test_connector_detection()
    test_conjunction_detection()
    test_label_consistency()
    test_model_predictions()
    test_sentence_end_always_split()
    test_unclosed_paren_not_split()
    print(f"\n全部通过 ✓")


if __name__ == "__main__":
    main()