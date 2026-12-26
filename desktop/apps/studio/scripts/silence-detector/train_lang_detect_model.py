"""
语言识别模型训练脚本

替代 simul-interpret.ts:976 的中文检测：
  const isChinese = /[\\u4e00-\\u9fff]/.test(text.trim()) && !/[a-zA-Z\\u0400-\\u04FF\\u0500-\\u052F]/.test(text.trim().slice(0, 20));

问题：'OK 我现在用中文回答' 前20字符含 'OK' → 误判为非中文 → 重复翻译

用逻辑回归学习：文本主要语言是否为中文
特征：
  1. chinese_ratio: 中文字符/可见字符数
  2. english_ratio: 英文字符/可见字符数
  3. first_20_chinese_ratio: 前20字符中文字符比例
  4. first_20_english_ratio: 前20字符英文字符比例
  5. chinese_count_norm: 中文字符数（归一化）
  6. english_count_norm: 英文字符数（归一化）
  7. chinese_dominance: (中文数-英文数)/总数
  8. has_chinese: 是否有中文字符
"""

import json
import re
import random
import os
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
import numpy as np

random.seed(42)


def count_chinese(text):
    return sum(1 for c in text if '\u4e00' <= c <= '\u9fff')


def count_english(text):
    return sum(1 for c in text if c.isascii() and c.isalpha())


def count_visible(text):
    return sum(1 for c in text if c.isalpha() or c.isdigit())


def extract_features(text):
    text = text.strip()
    total = max(count_visible(text), 1)
    cn = count_chinese(text)
    en = count_english(text)

    first20 = text[:20]
    f20_total = max(count_visible(first20), 1)
    f20_cn = count_chinese(first20)
    f20_en = count_english(first20)

    return [
        cn / total,
        en / total,
        f20_cn / f20_total,
        f20_en / f20_total,
        min(cn, 100) / 100.0,
        min(en, 100) / 100.0,
        (cn - en) / total,
        1.0 if cn > 0 else 0.0,
    ]


PURE_CHINESE = [
    "今天天气很好，我们去公园散步吧。",
    "请问您需要什么帮助？我可以为您推荐几种方案。",
    "好的，我现在就用中文回答您的问题。",
    "测试已经全部通过了，可以合并到主分支。",
    "这个功能分为三个阶段，第一阶段是数据收集，第二阶段是模型训练，第三阶段是部署上线。",
    "请注意，这个操作不可逆，所以在执行之前请务必确认。",
    "如果网络连接正常，整个流程通常需要五到十分钟。",
    "我们建议使用最新版本，因为它修复了几个重要的安全漏洞。",
    "今天的报告到此结束，感谢大家的参与，下次会议定在下周三同一时间。",
    "根据日志分析，问题出现在凌晨两点左右，当时正好有一批定时任务在执行。",
    "好的，那我们就先讨论第一个议题，等这个讨论完了再进入下一个。",
    "系统会在检测到异常时自动告警，同时会尝试自动恢复，以减少人工介入。",
    "虽然这个方案不是最优的，但是在当前条件下已经是最合理的选择了。",
    "我们需要在保证质量的前提下尽快发布，所以每个环节都要严格把控。",
    "好的，我已经把修改提交了，请您查看一下有没有什么问题。",
]

PURE_ENGLISH = [
    "The weather is nice today, let's go for a walk in the park.",
    "How can I help you? I can recommend several options for you.",
    "Sure, I will now answer your question in English.",
    "All tests have passed, we can merge to the main branch.",
    "This feature has three phases: data collection, model training, and deployment.",
    "Please note that this operation is irreversible, so please confirm before proceeding.",
    "If the network connection is normal, the whole process usually takes five to ten minutes.",
    "We recommend using the latest version because it fixes several important security vulnerabilities.",
    "That concludes today's report, thank you all for participating.",
    "Based on the log analysis, the issue occurred around 2 AM when a batch of scheduled tasks were running.",
    "OK, let's discuss the first topic first, and then move on to the next one.",
    "The system will automatically alert when anomalies are detected and attempt to recover.",
    "Although this solution is not optimal, it is the most reasonable choice under current conditions.",
    "We need to release as soon as possible while ensuring quality, so every step must be strictly controlled.",
    "OK, I have submitted the changes, please review and let me know if there are any issues.",
]

CHINESE_DOMINANT_MIXED = [
    "OK 我现在用中文回答您的问题。",
    "好的，the result is good 所以我们继续。",
    "是的，test passed 了，可以合并。",
    "你好，I need help with something。",
    "根据 testing 结果，系统在 high concurrency 下表现稳定。",
    "好的，那我们就先 discuss 第一个 topic。",
    "这个 bug 已经 fix 了，请 verify 一下。",
    "是的，API 返回 200，说明配置正确。",
    "好的，我已经把 PR 提交了，please review。",
    "系统检测到 error，已自动 retry，现在恢复了。",
    "请注意，这个 parameter 是 optional 的。",
    "好的，我这就去处理，预计在 1 小时内 complete。",
    "虽然这个 feature 还在 beta 阶段，但是基本可用。",
    "我们需要 update 文档，然后 deploy 到生产环境。",
    "好的，meeting 纪要我已经整理好了，会后发给大家。",
]

ENGLISH_DOMINANT_MIXED = [
    "OK 我现在 will answer in English.",
    "Sure, 结果 is good so we continue.",
    "Yes, the test 通过了, we can merge.",
    "Hello, 我需要 help with something.",
    "Based on 测试 results, the system is stable under high concurrency.",
    "OK, let's 先讨论 the first topic.",
    "This bug 已经修复了, please verify.",
    "Yes, the API 返回 200, which means the config is correct.",
    "OK, I have submitted the PR, 请审查.",
    "The system detected an 错误, auto-retried, and is now recovered.",
    "Please note that this 参数 is optional.",
    "OK, I will handle it now, 预计 1 hour to complete.",
    "Although this 功能 is still in beta, it is basically usable.",
    "We need to 更新 the docs, then deploy to production.",
    "OK, the meeting 纪要 is ready, will send after the meeting.",
]

SHORT_CHINESE = [
    "好的", "是的", "不对", "可以", "不行", "当然", "确实",
    "请注意", "根据测试", "结果显示", "系统检测",
    "好的，请问", "是的，没错", "不对，应该", "可以，没问题",
    "好的，我知道了", "是的，就这样", "不对，再想想",
]

SHORT_ENGLISH = [
    "OK", "Yes", "No", "Sure", "Maybe", "Of course", "Exactly",
    "Please note", "Based on testing", "Results show", "System detected",
    "OK, please", "Yes, exactly", "No, should be", "Sure, no problem",
    "OK, I see", "Yes, that's it", "No, think again",
]


def generate_samples():
    samples = []

    for text in PURE_CHINESE:
        samples.append((extract_features(text), 1, text))
    for text in PURE_ENGLISH:
        samples.append((extract_features(text), 0, text))
    for text in CHINESE_DOMINANT_MIXED:
        samples.append((extract_features(text), 1, text))
    for text in ENGLISH_DOMINANT_MIXED:
        samples.append((extract_features(text), 0, text))
    for text in SHORT_CHINESE:
        samples.append((extract_features(text), 1, text))
    for text in SHORT_ENGLISH:
        samples.append((extract_features(text), 0, text))

    edge_cases = [
        ("", 0), ("   ", 0), ("12345", 0), ("。。。", 0),
        ("...", 0), ("123 456", 0), ("!@#$%", 0),
        ("1.2.3", 0), ("---", 0), ("(),", 0),
    ]
    for text, label in edge_cases:
        samples.append((extract_features(text), label, text))

    cn_words = ["好的", "是的", "不对", "可以", "请注意", "根据测试", "系统检测", "用户反馈",
                "我们建议", "需要确认", "已经完成", "正在处理", "测试通过", "问题定位", "方案可行"]
    en_words = ["OK", "Yes", "No", "Sure", "Please note", "Based on testing", "System detected",
                "We recommend", "Need to confirm", "Completed", "Processing", "Test passed",
                "Issue found", "Solution works", "Looks good"]

    for _ in range(400):
        n_cn = random.randint(1, 5)
        n_en = random.randint(1, 5)

        parts_cn = [random.choice(cn_words) for _ in range(n_cn)]
        parts_en = [random.choice(en_words) for _ in range(n_en)]

        if random.random() < 0.5:
            text = " ".join(parts_cn) + " " + " ".join(parts_en)
        else:
            text = " ".join(parts_en) + " " + " ".join(parts_cn)

        cn_count = count_chinese(text)
        total = max(count_visible(text), 1)
        cn_ratio = cn_count / total
        label = 1 if cn_ratio > 0.3 else 0
        samples.append((extract_features(text), label, text))

    for _ in range(200):
        n = random.randint(2, 6)
        parts = []
        cn_total = 0
        for _ in range(n):
            if random.random() < 0.5:
                w = random.choice(cn_words)
                cn_total += count_chinese(w)
            else:
                w = random.choice(en_words)
            parts.append(w)
        text = " ".join(parts)
        total = max(count_visible(text), 1)
        cn_ratio = cn_total / total
        label = 1 if cn_ratio > 0.3 else 0
        samples.append((extract_features(text), label, text))

    return samples


def main():
    print("=" * 60)
    print("语言识别模型训练")
    print("=" * 60)

    samples = generate_samples()
    print(f"\n训练样本: {len(samples)} 个")

    X = np.array([s[0] for s in samples])
    y = np.array([s[1] for s in samples])

    print(f"中文样本: {y.sum()} ({y.mean()*100:.1f}%)")
    print(f"非中文样本: {len(y) - y.sum()} ({(1-y.mean())*100:.1f}%)")

    feature_names = [
        "chinese_ratio", "english_ratio", "first_20_cn_ratio", "first_20_en_ratio",
        "cn_count_norm", "en_count_norm", "cn_dominance", "has_chinese",
    ]

    model = LogisticRegression(max_iter=2000, C=1.0, solver="lbfgs", random_state=42)
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练准确率: {train_acc*100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折交叉验证: {cv_scores.mean()*100:.2f}% ± {cv_scores.std()*100:.2f}%")

    cv_f1 = cross_val_score(model, X, y, cv=cv, scoring="f1")
    print(f"F1: {cv_f1.mean()*100:.2f}% ± {cv_f1.std()*100:.2f}%")

    print("\n特征权重:")
    for name, coef in zip(feature_names, model.coef_[0]):
        print(f"  {name:25s} {coef:+.4f}")
    print(f"  {'bias':25s} {model.intercept_[0]:+.4f}")

    print("\n关键测试用例（原正则误判的）:")
    test_cases = [
        ("OK 我现在用中文回答您的问题。", 1, "前20含OK，原正则误判非中文"),
        ("好的，the result is good 所以我们继续。", 1, "前20含the，原正则误判非中文"),
        ("是的，test passed 了，可以合并。", 1, "前20含test，原正则误判非中文"),
        ("你好，I need help with something。", 0, "英文为主，需翻译"),
        ("OK", 0, "纯英文"),
        ("好的", 1, "纯中文"),
        ("Hello, how are you?", 0, "纯英文"),
        ("今天天气很好", 1, "纯中文"),
        ("OK I will now answer in English.", 0, "英文为主"),
        ("好的，请问您还有其他问题吗？", 1, "纯中文"),
    ]
    correct = 0
    for text, expected, desc in test_cases:
        feats = extract_features(text)
        pred = model.predict([feats])[0]
        prob = model.predict_proba([feats])[0][1]
        mark = "✓" if pred == expected else "✗"
        print(f"  {mark} '{text[:30]}': pred={pred} prob={prob:.3f} expected={expected} — {desc}")
        if pred == expected:
            correct += 1
    print(f"  {correct}/{len(test_cases)} 正确")

    output = {
        "featureNames": feature_names,
        "weights": model.coef_[0].tolist(),
        "bias": model.intercept_[0].tolist(),
        "metrics": {
            "trainAccuracy": train_acc,
            "cvAccuracy": cv_scores.mean(),
            "cvStd": cv_scores.std(),
            "cvF1": cv_f1.mean(),
            "nSamples": len(samples),
            "nPositive": int(y.sum()),
            "nNegative": int(len(y) - y.sum()),
        },
    }

    out_path = os.path.join(os.path.dirname(__file__), "lang_detect_model.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n模型已保存到 {out_path}")


if __name__ == "__main__":
    main()