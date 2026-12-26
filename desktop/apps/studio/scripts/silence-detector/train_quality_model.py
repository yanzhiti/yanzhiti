"""翻译输出质量评估模型训练。

解决同传翻译质量不稳定的真实问题：翻译输出可能过长/过短、数字丢失、
源文本泄漏、重复词等。自动评估输出质量，低质量时提示用户或触发重试。

集成点：simul-interpret.ts 翻译完成后（line 542），有源文本 text + 目标 tr.text。
低质量 → logEvent + 推前端提示（遵循记忆 feedback_debug_info_must_show_in_ui）。

特征（8个，对比源/目标）：
  length_ratio        target_len / source_len
  digit_consistency   源数字保留率（0-1）
  punctuation_preserve 标点保留率
  has_source_leak     源语言字符泄漏到目标（0/1）
  target_repeat_ratio 目标重复词占比
  source_cjk_ratio    源 CJK 占比
  target_cjk_ratio    目标 CJK 占比
  cjk_shift_ratio     CJK 占比变化绝对值

标签：0=合格, 1=质量差（需重试/标记）
"""

from __future__ import annotations

import json
import re
import random
import unicodedata
from collections import Counter

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix

RNG = random.Random(42)
FEATURE_NAMES = [
    "length_ratio",
    "digit_consistency",
    "punctuation_preserve",
    "has_source_leak",
    "target_repeat_ratio",
    "source_cjk_ratio",
    "target_cjk_ratio",
    "cjk_shift_ratio",
]


def _is_cjk(c: str) -> bool:
    cat = unicodedata.category(c)
    cp = ord(c)
    return ("\u4e00" <= c <= "\u9fff" or "\u3400" <= c <= "\u4dbf" or
            0x20000 <= cp <= 0x2a6df)


def _digits(text: str) -> set[str]:
    return set(re.findall(r"\d+", text))


def _puncts(text: str) -> set[str]:
    return {c for c in text if unicodedata.category(c).startswith("P")}


def extract_features(source: str, target: str) -> np.ndarray:
    s = source.strip()
    t = target.strip()
    sn = len(s)
    tn = len(t)
    feats = np.zeros(8, dtype=np.float32)

    if sn == 0 or tn == 0:
        feats[0] = 0.0
        return feats

    feats[0] = tn / sn

    s_digits = _digits(s)
    if s_digits:
        t_digits = _digits(t)
        preserved = sum(1 for d in s_digits if d in t_digits)
        feats[1] = preserved / len(s_digits)
    else:
        feats[1] = 1.0

    s_puncts = _puncts(s)
    if s_puncts:
        t_puncts = _puncts(t)
        preserved = sum(1 for p in s_puncts if p in t_puncts)
        feats[2] = preserved / len(s_puncts)
    else:
        feats[2] = 1.0

    s_cjk = sum(1 for c in s if _is_cjk(c))
    t_cjk = sum(1 for c in t if _is_cjk(c))
    s_cjk_ratio = s_cjk / sn
    t_cjk_ratio = t_cjk / tn
    feats[5] = s_cjk_ratio
    feats[6] = t_cjk_ratio
    feats[7] = abs(s_cjk_ratio - t_cjk_ratio)

    if s_cjk_ratio > 0.3 and t_cjk_ratio > 0.2:
        feats[3] = 1.0
    elif s_cjk_ratio < 0.1 and t_cjk_ratio > 0.15:
        feats[3] = 1.0
    else:
        feats[3] = 0.0

    words = t.split()
    if len(words) >= 3:
        counts = Counter(words)
        repeat = sum(c - 1 for c in counts.values() if c > 1)
        feats[4] = repeat / len(words)
    elif tn >= 4:
        grams = [t[i:i + 2] for i in range(tn - 1)]
        counts = Counter(grams)
        repeat = sum(c - 1 for c in counts.values() if c > 1)
        feats[4] = repeat / len(grams)
    else:
        feats[4] = 0.0

    return feats


NORMAL_PAIRS = [
    ("你好，今天天气真好", "Hello, the weather is really nice today"),
    ("我想订一张去北京的机票", "I'd like to book a flight to Beijing"),
    ("会议将在下午三点开始", "The meeting will start at 3 PM"),
    ("请把这份文件翻译成英文", "Please translate this document into English"),
    ("这个算法的时间复杂度是 O(n log n)", "The time complexity of this algorithm is O(n log n)"),
    ("如果你有任何问题，请随时联系我", "If you have any questions, please feel free to contact me"),
    ("我们FPGA验证需要3天时间", "Our FPGA verification needs 3 days"),
    ("项目预算是50万元", "The project budget is 500,000 yuan"),
    ("Hello, how are you today?", "你好，今天怎么样？"),
    ("The system performance improved by 30 percent", "系统性能提升了百分之30"),
    ("We need to finish this project by next Friday", "我们需要在下周五之前完成这个项目"),
    ("Can you help me explain this concept?", "你能帮我解释一下这个概念吗$"),
    ("According to the latest data, user satisfaction has significantly improved",
     "根据最新数据，用户满意度有了显著提升"),
    ("The meeting will start at 3 PM, please be on time",
     "会议将在下午三点开始，请大家准时参加"),
    ("This technology can significantly reduce energy consumption",
     "这项技术可以大幅降低能耗"),
    ("实验结果表明，这种方法在大多数情况下都有效",
     "Experimental results show that this method works in most cases"),
    ("我们将在明天上午10点召开全体会议",
     "We will hold an all-hands meeting at 10 AM tomorrow"),
    ("如果延迟超过100毫秒就触发告警",
     "Trigger an alert if the delay exceeds 100 milliseconds"),
]

BAD_PATTERNS = [
    ("你好，今天天气真好", "Hello nice nice nice nice nice"),
    ("我想订一张去北京的机票", "Book"),
    ("会议将在下午三点开始", "The meeting will start at 3 PM The meeting will start at 3 PM The meeting will start at 3 PM"),
    ("项目预算是50万元", "The project budget is yuan"),
    ("Hello, how are you today?", "你好你好你好你好你好你好"),
    ("The system performance improved by 30 percent", "系统性能提升了百分之"),
    ("We need to finish this project by next Friday", "We need to finish this project by next Friday"),
    ("这个算法的时间复杂度是 O(n log n)", "这个算法的时间复杂度是 O(n log n)"),
    ("如果你有任何问题，请随时联系我", "If you have any questions, please feel free to contact me 如果你有任何问题"),
    ("According to the latest data", "根据最新数据根据最新数据根据最新数据"),
    ("Can you help me explain this concept?", "你能帮我解释一下这个概念吗你能帮我解释一下这个概念吗"),
    ("The meeting will start at 3 PM", "会议将在下午三点开始会议将在"),
    ("项目预算是50万元", "The project budget is 500,000 yuan 项目预算是50万元"),
    ("如果延迟超过100毫秒就触发告警", "Trigger an alert if the delay exceeds milliseconds"),
]


def gen_normal() -> tuple[str, str]:
    return RNG.choice(NORMAL_PAIRS)


def gen_bad() -> tuple[str, str]:
    s, t = RNG.choice(BAD_PATTERNS)
    variants = [(s, t)]
    if RNG.random() < 0.3:
        variants.append((s, t + " " + t))
    if RNG.random() < 0.2:
        variants.append((s, t[:max(1, len(t) // 4)]))
    if RNG.random() < 0.2:
        words = t.split()
        if len(words) > 2:
            variants.append((s, " ".join(words[:1] + words[:1] + words[:1])))
    return RNG.choice(variants)


def main() -> None:
    print("=== 翻译质量评估模型训练 ===")
    print("生成训练数据...")
    X_list, y_list = [], []

    for _ in range(1200):
        s, t = gen_normal()
        X_list.append(extract_features(s, t))
        y_list.append(0)
    for _ in range(1200):
        s, t = gen_bad()
        X_list.append(extract_features(s, t))
        y_list.append(1)

    X = np.stack(X_list)
    y = np.array(y_list)
    print(f"  样本数: {len(y)} (合格={np.sum(y==0)}, 质量差={np.sum(y==1)})")

    n = len(y)
    perm = np.random.RandomState(42).permutation(n)
    split = int(n * 0.85)
    train_idx, test_idx = perm[:split], perm[split:]
    X_train, y_train = X[train_idx], y[train_idx]
    X_test, y_test = X[test_idx], y[test_idx]
    print(f"训练集: {len(train_idx)}, 测试集: {len(test_idx)}")

    print("\n--- 训练逻辑回归 ---")
    model = LogisticRegression(max_iter=2000, C=1.0, solver="lbfgs")
    model.fit(X_train, y_train)
    train_acc = model.score(X_train, y_train)
    test_acc = model.score(X_test, y_test)
    print(f"训练准确率: {train_acc:.4f}")
    print(f"测试准确率: {test_acc:.4f}")
    y_pred = model.predict(X_test)
    print(classification_report(y_test, y_pred, target_names=["合格", "质量差"], zero_division=0))
    print("混淆矩阵 (行=真实, 列=预测, 0=合格 1=质量差):")
    print(confusion_matrix(y_test, y_pred))

    print("\n--- 模型系数 ---")
    print(f"截距 (bias): {model.intercept_[0]:.6f}")
    for name, coef in zip(FEATURE_NAMES, model.coef_[0]):
        print(f"  {name}: {coef:.6f}")

    print("\n--- 边界测试 ---")
    tests = [
        ("你好世界", "Hello world", "正常短句", 0),
        ("你好世界", "Hello world Hello world Hello world", "目标重复", 1),
        ("项目预算是50万元", "The project budget is yuan", "数字丢失", 1),
        ("Hello how are you", "你好你好你好你好", "目标重复中文", 1),
        ("这个算法的时间复杂度是 O(n log n)", "The time complexity is O(n log n)", "正常技术句", 0),
        ("如果延迟超过100毫秒就触发告警", "Trigger alert if delay exceeds 100 ms", "正常数字保留", 0),
        ("会议将在下午三点开始", "The meeting will start at 3 PM The meeting will start at 3 PM", "整句重复", 1),
        ("你好", "Hello, nice to meet you. How are you today?", "正常扩展", 0),
    ]
    correct = 0
    for s, t, desc, expected in tests:
        feats = extract_features(s, t)
        pred = model.predict([feats])[0]
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} {desc}: ML={pred} 期望={expected}")
    print(f"边界测试: {correct}/{len(tests)}")

    export = {
        "model_type": "logistic_regression",
        "feature_names": FEATURE_NAMES,
        "weights": [float(c) for c in model.coef_[0]],
        "bias": float(model.intercept_[0]),
        "metrics": {
            "train_accuracy": train_acc,
            "test_accuracy": test_acc,
            "n_train": len(train_idx),
            "n_test": len(test_idx),
        },
        "description": "翻译质量评估: 0=合格, 1=质量差(重试/标记)",
    }
    out_path = "quality_model.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(export, f, indent=2, ensure_ascii=False)
    print(f"\n模型已导出: {out_path}")


if __name__ == "__main__":
    main()