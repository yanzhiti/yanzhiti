"""
TTS 语速调整模型训练脚本

替代 edge-tts.ts:79 的固定 rate='+0%'。
同传场景下，源语语速快时译文应加速（否则越积越多），队列空时应放慢（提升可听性）。

特征：
  1. text_length: 译文字符数（归一化）
  2. queue_depth: TTS队列深度（归一化）
  3. tts_turn: 当前TTS轮次（归一化）
  4. is_chinese: 译文是否中文
  5. has_question: 是否有问句
  6. has_long_sentence: 是否有长句（>50字符）
  7. punct_density: 标点密度
  8. digit_density: 数字密度

标签：0=减速(-10%), 1=正常(0%), 2=加速(+20%)
"""

import json
import re
import random
import os
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
import numpy as np

random.seed(42)

PUNCT_CHARS = set("。，、！？；：""''（）【】《》,.!?;:\"'()[]<>")


def is_chinese_text(text):
    cn = sum(1 for c in text if '\u4e00' <= c <= '\u9fff')
    return cn > len(text) * 0.3


def extract_features(text, queue_depth, tts_turn):
    text = text.strip()
    length = max(len(text), 1)
    punct_count = sum(1 for c in text if c in PUNCT_CHARS)
    digit_count = sum(1 for c in text if c.isdigit())

    return [
        min(len(text), 200) / 200.0,
        min(queue_depth, 10) / 10.0,
        min(tts_turn, 20) / 20.0,
        1.0 if is_chinese_text(text) else 0.0,
        1.0 if any(c in text for c in "？?") else 0.0,
        1.0 if len(text) > 50 else 0.0,
        punct_count / length,
        digit_count / length,
    ]


def label_rate(text, queue_depth, tts_turn):
    if queue_depth >= 3:
        return 2
    if len(text) > 80:
        return 2
    if queue_depth == 0 and len(text) < 15:
        return 0
    if len(text) < 8:
        return 0
    return 1


SHORT_SENTENCES = [
    "好的。", "是的。", "不对。", "可以。", "不行。", "当然。", "确实。",
    "好的，我知道了。", "是的，没错。", "不对，应该不是。",
    "OK.", "Yes.", "No.", "Sure.", "Of course.",
    "好的，请问。", "是的，就这样。", "可以，没问题。",
    "我明白了。", "我知道了。", "没问题。",
]

MEDIUM_SENTENCES = [
    "测试已经全部通过了，可以合并到主分支。",
    "如果网络连接正常，整个流程通常需要五到十分钟。",
    "我们建议使用最新版本，因为它修复了几个重要的安全漏洞。",
    "好的，我已经把修改提交了，请您查看一下有没有什么问题。",
    "系统会在检测到异常时自动告警，同时会尝试自动恢复。",
    "The system will automatically alert when anomalies are detected.",
    "We recommend using the latest version for security fixes.",
    "If the network is normal, the process takes about five to ten minutes.",
    "请问您需要什么帮助？我可以为您推荐几种方案。",
    "根据测试结果，系统在高并发下表现稳定，平均响应时间为200毫秒。",
]

LONG_SENTENCES = [
    "这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练，第三阶段是部署上线，每个阶段都有明确的验收标准。",
    "根据最新的用户调研，大家最关心的三个问题分别是速度、稳定性和易用性，我们需要在下一个版本中重点优化这几个方面。",
    "虽然这个方案在理论上可行，但是在实际应用中可能会遇到一些挑战，比如性能瓶颈、兼容性问题和用户接受度等。",
    "This feature is divided into three phases: data collection, model training, and deployment, each with clear acceptance criteria.",
    "According to the latest user research, the three most concerning issues are speed, stability, and usability, which we need to focus on in the next version.",
    "Although this solution is theoretically feasible, it may encounter some challenges in practice, such as performance bottlenecks, compatibility issues, and user acceptance.",
]


def generate_samples():
    samples = []

    for _ in range(300):
        text = random.choice(SHORT_SENTENCES)
        queue = random.randint(0, 5)
        turn = random.randint(1, 10)
        feats = extract_features(text, queue, turn)
        label = label_rate(text, queue, turn)
        samples.append((feats, label, text, queue))

    for _ in range(500):
        text = random.choice(MEDIUM_SENTENCES)
        queue = random.randint(0, 5)
        turn = random.randint(1, 10)
        feats = extract_features(text, queue, turn)
        label = label_rate(text, queue, turn)
        samples.append((feats, label, text, queue))

    for _ in range(300):
        text = random.choice(LONG_SENTENCES)
        queue = random.randint(0, 5)
        turn = random.randint(1, 10)
        feats = extract_features(text, queue, turn)
        label = label_rate(text, queue, turn)
        samples.append((feats, label, text, queue))

    for _ in range(400):
        n_words = random.randint(3, 15)
        words = []
        for _ in range(n_words):
            if random.random() < 0.5:
                words.append(random.choice(["好的", "是的", "可以", "需要", "确认", "完成", "处理", "通过", "问题", "方案"]))
            else:
                words.append(random.choice(["OK", "yes", "no", "sure", "need", "confirm", "done", "process", "pass", "issue"]))
        text = " ".join(words) + random.choice(["。", ".", "？", "?", "，", ","])
        queue = random.randint(0, 8)
        turn = random.randint(1, 15)
        feats = extract_features(text, queue, turn)
        label = label_rate(text, queue, turn)
        samples.append((feats, label, text, queue))

    return samples


def main():
    print("=" * 60)
    print("TTS 语速调整模型训练")
    print("=" * 60)

    samples = generate_samples()
    print(f"\n训练样本: {len(samples)} 个")

    X = np.array([s[0] for s in samples])
    y = np.array([s[1] for s in samples])

    for cls in [0, 1, 2]:
        count = (y == cls).sum()
        print(f"  类{cls} ({'减速' if cls==0 else '正常' if cls==1 else '加速'}): {count} ({count/len(y)*100:.1f}%)")

    feature_names = [
        "text_length", "queue_depth", "tts_turn", "is_chinese",
        "has_question", "has_long_sentence", "punct_density", "digit_density",
    ]

    model = LogisticRegression(max_iter=2000, C=1.0, solver="lbfgs", random_state=42)
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练准确率: {train_acc*100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折交叉验证: {cv_scores.mean()*100:.2f}% ± {cv_scores.std()*100:.2f}%")

    print("\n特征权重 (每类):")
    for i, name in enumerate(feature_names):
        print(f"  {name:25s} 减速={model.coef_[0][i]:+.3f}  正常={model.coef_[1][i]:+.3f}  加速={model.coef_[2][i]:+.3f}")
    print(f"  {'bias':25s} 减速={model.intercept_[0]:+.3f}  正常={model.intercept_[1]:+.3f}  加速={model.intercept_[2]:+.3f}")

    print("\n关键测试用例:")
    test_cases = [
        ("好的。", 0, 1, "队列空+短句→减速"),
        ("好的。", 5, 1, "队列深+短句→加速"),
        ("测试已经全部通过了，可以合并到主分支。", 1, 3, "中等长度+队列浅→正常"),
        ("这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练。", 0, 5, "长句→加速"),
        ("这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练。", 3, 5, "长句+队列深→加速"),
        ("好的，我知道了。", 0, 2, "短句+队列空→减速"),
        ("请问您需要什么帮助？我可以为您推荐几种方案。", 1, 4, "中等+问句→正常"),
        ("好的。", 3, 1, "短句+队列深→加速"),
        ("根据测试结果，系统在高并发下表现稳定。", 0, 8, "中等+队列空→正常"),
        ("是的。", 0, 1, "极短+队列空→减速"),
    ]
    correct = 0
    for text, queue, turn, desc in test_cases:
        feats = extract_features(text, queue, turn)
        pred = model.predict([feats])[0]
        expected = label_rate(text, queue, turn)
        mark = "✓" if pred == expected else "✗"
        rate_str = {0: "减速", 1: "正常", 2: "加速"}[int(pred)]
        print(f"  {mark} q={queue} len={len(text):3d} → {rate_str} — {desc}")
        if pred == expected:
            correct += 1
    print(f"  {correct}/{len(test_cases)} 正确")

    output = {
        "featureNames": feature_names,
        "weights": model.coef_.tolist(),
        "bias": model.intercept_.tolist(),
        "metrics": {
            "trainAccuracy": train_acc,
            "cvAccuracy": cv_scores.mean(),
            "cvStd": cv_scores.std(),
            "nSamples": len(samples),
        },
        "rateMap": {-10: "-10%", 0: "+0%", 20: "+20%"},
    }

    out_path = os.path.join(os.path.dirname(__file__), "tts_rate_model.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n模型已保存到 {out_path}")


if __name__ == "__main__":
    main()