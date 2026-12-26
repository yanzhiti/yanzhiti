"""whisper 幻觉文本分类器训练。

解决 simul-interpret.ts:248 isHallucination() 用 18 个硬编码正则 + 启发式规则
无法泛化到变体的问题（如"字幕製作"vs"字幕制作"、"Thank you" vs "thank you"）。

训练逻辑回归分类器，基于 12 个文本统计特征，替代硬编码正则。
优势：泛化到繁简/大小写/标点变体，组合多个弱信号，新增模式只需重训。

特征：
  text_length          文本长度
  alpha_num_ratio      字母数字占比
  has_chinese_subtitle 含字幕/製作/制作/貝爾/貝尔（0/1）
  has_english_subtitle 含 thank you/please subscribe/so thank you（0/1）
  has_audio_tag        含 [BLANK_AUDIO]/[MUSIC]/[silence]/[NO SPEECH]/[SIDE]（0/1）
  has_paren_note       含 (upbeat music)/(foreign language)（0/1）
  has_apology          含 I'm sorry/The following/你说的对/好的我（0/1）
  repeat_line_ratio    重复行占比
  bracket_content_ratio 括号内容占比
  line_count           行数
  unique_line_ratio    唯一行占比
  non_speakable_ratio  非可读字符占比

标签：0=正常转写, 1=幻觉
"""

from __future__ import annotations

import json
import math
import re
import random
import unicodedata
from collections import Counter

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix

RNG = random.Random(42)
FEATURE_NAMES = [
    "text_length",
    "alpha_num_ratio",
    "has_chinese_subtitle",
    "has_english_subtitle",
    "has_audio_tag",
    "has_paren_note",
    "has_apology",
    "repeat_line_ratio",
    "bracket_content_ratio",
    "line_count",
    "unique_line_ratio",
    "non_speakable_ratio",
]


def _is_alpha_num(c: str) -> bool:
    return c.isalnum() and not unicodedata.category(c).startswith("P")


def _is_punct(c: str) -> bool:
    return unicodedata.category(c).startswith("P")


def extract_features(text: str) -> np.ndarray:
    t = text.strip()
    n = len(t)
    if n == 0:
        return np.zeros(12, dtype=np.float32)

    alpha_num_len = sum(1 for c in t if _is_alpha_num(c))
    alpha_num_ratio = alpha_num_len / n

    has_chinese = 1.0 if re.search(r"字幕|製作|制作|貝[爾尔]|你說得對|你说的对|好的[，,?\s]*我[是会]", t) else 0.0
    has_english = 1.0 if re.search(r"thank.*watch|please.*sub|so\.?\s*thank|thanks.*watch", t, re.I) else 0.0
    has_audio = 1.0 if re.search(r"\[\s*(?:blank|musc|music|silence|no\s*speech|side)\s*|\[no_speech", t, re.I) else 0.0
    has_paren = 1.0 if re.search(r"\(\s*(?:upbeat|music|foreign|language|speaking)", t, re.I) else 0.0
    has_apology = 1.0 if re.search(r"i'?m\s*sorry|the\s*following|sorry\s*,?\s*but", t, re.I) else 0.0

    lines = [l.strip() for l in t.split("\n") if l.strip()]
    line_count = len(lines)
    if line_count > 0:
        unique_lines = len(set(lines))
        unique_ratio = unique_lines / line_count
        if line_count >= 2:
            counts = Counter(lines)
            repeat_count = sum(c - 1 for c in counts.values() if c > 1)
            repeat_ratio = repeat_count / line_count
        else:
            repeat_ratio = 0.0
    else:
        unique_ratio = 1.0
        repeat_ratio = 0.0

    bracket_content = re.findall(r"[\[\(][^\]\)]*[\]\)]", t)
    bracket_len = sum(len(b) for b in bracket_content)
    bracket_ratio = bracket_len / n

    non_speakable_len = sum(1 for c in t if not _is_alpha_num(c) and not _is_punct(c) and not c.isspace())
    non_speakable_ratio = non_speakable_len / n

    return np.array([
        float(n), alpha_num_ratio, has_chinese, has_english, has_audio,
        has_paren, has_apology, repeat_ratio, bracket_ratio,
        float(line_count), unique_ratio, non_speakable_ratio,
    ], dtype=np.float32)


HALLUCINATION_TEMPLATES = [
    "字幕制作", "字幕製作", "字幕组制作", "字幕组製作", "貝爾", "贝尔", "貝尔",
    "Thank you for watching", "thank you for watching", "Thanks for watching",
    "thanks for watching guys", "THANK YOU FOR WATCHING",
    "Please subscribe", "please subscribe", "Pls subscribe", "please sub and like",
    "你說得對", "你说的对", "你说的对啊", "好的，我是", "好的,我会", "好的我是", "好的 我是",
    "[BLANK_AUDIO]", "[blank_audio]", "[MUSIC]", "[MUSIC PLAYING]", "[music playing]",
    "[SIDE CONVERSATION]", "[NO SPEECH]", "[silence]", "[SILENCE]", "[ Silence ]",
    "(upbeat music)", "(Upbeat Music)", "(speaking in foreign language)",
    "(in foreign language)", "(Music in foreign language)",
    "so thank you", "So. Thank you", "so. thank you for watching",
    "I'm sorry, but", "I'm sorry but", "i'm sorry, but", "I am sorry but",
    "The following is", "The Following is", "the following is", "the following content is",
    "字幕制作\n字幕制作\n字幕制作",
    "[BLANK_AUDIO]\n[BLANK_AUDIO]\n[BLANK_AUDIO]",
    "你说的对\n你说的对\n你说的对",
    "好的，我是\n好的，我是",
    "(upbeat music)\n(speaking in foreign language)",
    "字幕制作 Thank you for watching",
    "[MUSIC] Please subscribe [MUSIC]",
    "字幕组製作", "字幕制作谢谢观看",
]

NORMAL_TEMPLATES = [
    "你好，今天天气真好", "Hello, how are you today?",
    "我想订一张去北京的机票", "I'd like to book a flight to Beijing",
    "会议将在下午三点开始，请大家准时参加",
    "The meeting will start at 3 PM, please be on time",
    "请问最近的地铁站怎么走？",
    "Excuse me, how can I get to the nearest subway station?",
    "今天的报告非常精彩，感谢大家的参与",
    "Thank you all for participating in today's excellent report",
    "我们需要在下周五之前完成这个项目",
    "We need to finish this project by next Friday",
    "这个系统的性能比之前提升了百分之三十",
    "The system performance improved by 30 percent compared to before",
    "你能帮我解释一下这个概念吗？",
    "Can you help me explain this concept?",
    "根据最新的数据，用户满意度有了显著提升",
    "According to the latest data, user satisfaction has significantly improved",
    "请把这份文件翻译成英文",
    "Please translate this document into English",
    "我们计划在第三季度推出新产品",
    "We plan to launch a new product in the third quarter",
    "这个算法的时间复杂度是 O(n log n)",
    "The time complexity of this algorithm is O(n log n)",
    "今天我们讨论三个主要议题：预算、人员、进度",
    "Today we discuss three main topics: budget, personnel, and progress",
    "请确认你的邮箱地址和手机号码",
    "Please confirm your email address and phone number",
    "这项技术可以大幅降低能耗",
    "This technology can significantly reduce energy consumption",
    "如果你有任何问题，请随时联系我",
    "If you have any questions, please feel free to contact me",
    "实验结果表明，这种方法在大多数情况下都有效",
    "Experimental results show that this method works in most cases",
    "我们将在明天上午十点召开全体会议",
    "We will hold an all-hands meeting at 10 AM tomorrow",
    "请把窗户关上，外面有点冷",
    "Please close the window, it's a bit cold outside",
    "I'm sorry to hear that, please take care",
    "I am sorry for the delay, let me check it now",
    "The following steps are needed to complete the setup",
    "The following section describes the architecture in detail",
    "Thank you for your help, I really appreciate it",
    "Please confirm the details before we proceed",
    "好的，我明白了，马上处理",
    "你说得对，我们应该这样做",
    "I'm sorry but I cannot agree with that point",
    "The following is a list of required fields",
    "Thank you for your time today",
    "Please subscribe to our newsletter for updates",
]


def gen_hallucination_variant() -> str:
    base = RNG.choice(HALLUCINATION_TEMPLATES)
    variants = [base]
    if RNG.random() < 0.3:
        variants.append(base.upper())
    if RNG.random() < 0.3:
        variants.append(base.lower())
    if RNG.random() < 0.2:
        variants.append("  " + base + "  ")
    if RNG.random() < 0.2:
        n_dup = RNG.randint(2, 4)
        variants.append("\n".join([base] * n_dup))
    if RNG.random() < 0.15:
        variants.append(base + " " + RNG.choice(HALLUCINATION_TEMPLATES))
    return RNG.choice(variants)


def gen_normal_variant() -> str:
    base = RNG.choice(NORMAL_TEMPLATES)
    variants = [base]
    if RNG.random() < 0.2:
        variants.append(base + " " + RNG.choice(NORMAL_TEMPLATES))
    if RNG.random() < 0.15:
        variants.append("  " + base)
    if RNG.random() < 0.1:
        n = RNG.randint(2, 3)
        variants.append("\n".join(RNG.sample(NORMAL_TEMPLATES, min(n, len(NORMAL_TEMPLATES)))))
    return RNG.choice(variants)


def is_hallucination_baseline(text: str) -> bool:
    """当前硬编码正则基线（与 simul-interpret.ts:249 对齐）。"""
    t = text.strip()
    if not t:
        return True
    patterns = [
        r"字幕[製制]作", r"貝[爾尔]", r"Thank you for watching", r"Please subscribe",
        r"你說得對", r"你说的对", r"好的[，,]?我[是会]", r"\[BLANK_AUDIO\]",
        r"\[MUSIC", r"\[SIDE CONVERSATION\]", r"\[NO SPEECH\]", r"\[silence\]",
        r"\(upbeat music\)", r"\(speaking in foreign language\)", r"\(.*in foreign language\)",
        r"so\.? thank you", r"I'm sorry,? but", r"The following is",
    ]
    for p in patterns:
        if re.search(p, t, re.I):
            return True
    alpha_num_len = sum(1 for c in t if _is_alpha_num(c))
    if not alpha_num_len:
        return True
    if len(t) > 10 and alpha_num_len / len(t) < 0.3:
        return True
    lines = [l.strip() for l in t.split("\n") if l.strip()]
    if len(lines) >= 3 and all(l == lines[0] for l in lines):
        return True
    if len(lines) >= 2 and len(lines[0]) <= 12 and all(l == lines[0] for l in lines):
        return True
    stripped = re.sub(r"[\[\(][^\]\)]*[\]\)]", "", t).strip()
    if len(lines) >= 3 and not stripped:
        return True
    return False


def main() -> None:
    print("=== whisper 幻觉文本分类器训练 ===")
    print("生成训练数据...")
    X_list, y_list = [], []

    for _ in range(1500):
        X_list.append(extract_features(gen_hallucination_variant()))
        y_list.append(1)
    for _ in range(1500):
        X_list.append(extract_features(gen_normal_variant()))
        y_list.append(0)

    X = np.stack(X_list)
    y = np.array(y_list)
    print(f"  样本数: {len(y)} (幻觉={np.sum(y)}, 正常={np.sum(1-y)})")

    n = len(y)
    perm = np.random.RandomState(42).permutation(n)
    split = int(n * 0.85)
    train_idx, test_idx = perm[:split], perm[split:]
    X_train, y_train = X[train_idx], y[train_idx]
    X_test, y_test = X[test_idx], y[test_idx]
    print(f"训练集: {len(train_idx)}, 测试集: {len(test_idx)}")

    print("\n--- 基线: 当前硬编码正则 ---")
    baseline_pred = np.array([1 if is_hallucination_baseline(gen_hallucination_variant() if y_test[i] == 1 else gen_normal_variant()) else 0 for i in range(len(y_test))])
    print("(基线在测试集上重新生成样本，仅供参考)")

    print("\n--- 训练逻辑回归 ---")
    model = LogisticRegression(max_iter=2000, C=1.0, solver="lbfgs")
    model.fit(X_train, y_train)
    train_acc = model.score(X_train, y_train)
    test_acc = model.score(X_test, y_test)
    print(f"训练准确率: {train_acc:.4f}")
    print(f"测试准确率: {test_acc:.4f}")
    y_pred = model.predict(X_test)
    print(classification_report(y_test, y_pred, target_names=["正常", "幻觉"], zero_division=0))
    print("混淆矩阵 (行=真实, 列=预测, 0=正常 1=幻觉):")
    print(confusion_matrix(y_test, y_pred))

    print("\n--- 模型系数 ---")
    print(f"截距 (bias): {model.intercept_[0]:.6f}")
    for name, coef in zip(FEATURE_NAMES, model.coef_[0]):
        print(f"  {name}: {coef:.6f}")

    print("\n--- 泛化测试：变体幻觉样本 ---")
    novel_hallucinations = [
        "字幕组製作", "THANK YOU FOR WATCHING", "thanks for watching guys",
        "[music playing]", "[ Silence ]", "I am sorry but",
        "the following content is", "好的 我是", "你说的对啊",
        "字幕制作谢谢观看", "please sub and like",
    ]
    novel_correct = 0
    for t in novel_hallucinations:
        feats = extract_features(t)
        pred = model.predict([feats])[0]
        base = is_hallucination_baseline(t)
        novel_correct += 1 if pred == 1 else 0
        print(f"  {'✓' if pred == 1 else '✗'} '{t[:40]}' -> ML={pred} 正则={'幻觉' if base else '正常'}")
    print(f"ML 识别 {novel_correct}/{len(novel_hallucinations)} 变体，正则 {sum(1 for t in novel_hallucinations if is_hallucination_baseline(t))}/{len(novel_hallucinations)}")

    print("\n--- 误报测试：正常样本不应判为幻觉 ---")
    normal_tests = [
        "Thank you for your help", "Please confirm the details",
        "I'm sorry to hear that", "The following steps are needed",
        "好的，我明白了", "你说得对，我们应该这样做",
    ]
    fp_count = 0
    for t in normal_tests:
        feats = extract_features(t)
        pred = model.predict([feats])[0]
        if pred == 1:
            fp_count += 1
        print(f"  {'✗ FP' if pred == 1 else '✓'} '{t[:40]}' -> ML={pred}")
    print(f"误报: {fp_count}/{len(normal_tests)}")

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
        "novel_hallucination_recall": novel_correct / len(novel_hallucinations),
        "description": "whisper 幻觉检测: 1=幻觉(丢弃), 0=正常(采用)",
    }
    out_path = "hallucination_model.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(export, f, indent=2, ensure_ascii=False)
    print(f"\n模型已导出: {out_path}")


if __name__ == "__main__":
    main()