"""
Agent 上下文压缩策略选择模型 — 逻辑回归（8特征→4类，softmax）

替代 agent.ts:2807-2909 的固定压缩参数：
  pressure_decay = 0.7, keep_recent = 0.25, budget_ratio = 0.6, summary_ratio = 0.2

4种策略：
  0: 温和（decay=0.85, keep=0.35, budget=0.7, summary=0.25）— 超窗少、消息少
  1: 标准（decay=0.7, keep=0.25, budget=0.6, summary=0.2）— 默认
  2: 激进（decay=0.5, keep=0.15, budget=0.4, summary=0.15）— 多次超窗、大量消息
  3: 紧急（decay=0.3, keep=0.1, budget=0.25, summary=0.1）— 持续超窗、小窗口
"""

import json
import random
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold

random.seed(42)
np.random.seed(42)


def extract_features(
    overflow: int,
    estimated_tokens: int,
    context_window: int,
    message_count: int,
    scale_ratio: float,
    has_summary: bool,
    tool_call_density: float,
    budget_pressure: float,
) -> list:
    return [
        min(overflow, 10) / 10.0,
        min(estimated_tokens, context_window * 2) / (context_window * 2) if context_window > 0 else 1.0,
        min(scale_ratio, 3.0) / 3.0,
        min(context_window, 262144) / 262144.0,
        min(message_count, 100) / 100.0,
        1.0 if has_summary else 0.0,
        min(tool_call_density, 1.0),
        min(budget_pressure, 2.0) / 2.0,
    ]


def expert_label(
    overflow: int,
    estimated_tokens: int,
    context_window: int,
    message_count: int,
    scale_ratio: float,
    has_summary: bool,
    tool_call_density: float,
    budget_pressure: float,
) -> int:
    if overflow >= 5:
        return 3
    if overflow >= 3:
        return 2
    if overflow >= 1:
        if context_window <= 8192:
            return 2
        if message_count > 50:
            return 2
        return 1
    if budget_pressure > 1.5:
        return 2
    if budget_pressure > 1.2:
        return 1
    if context_window <= 8192 and estimated_tokens > context_window * 0.5:
        if message_count > 30:
            return 1
        return 0
    if message_count > 60:
        return 1
    if message_count > 80 and budget_pressure > 1.0:
        return 2
    if scale_ratio > 2.0 and estimated_tokens > context_window * 0.5:
        return 1
    return 0


def generate_dataset():
    X, y, meta = [], [], []

    configs = [
        (0, 1000, 8192, 5, 1.0, False, 0.1, 0.12),
        (0, 4000, 8192, 10, 1.0, False, 0.2, 0.49),
        (0, 6000, 8192, 15, 1.0, False, 0.3, 0.73),
        (0, 7000, 8192, 20, 1.0, True, 0.3, 0.85),
        (1, 9000, 8192, 25, 1.2, False, 0.4, 1.1),
        (1, 10000, 8192, 30, 1.5, True, 0.5, 1.22),
        (2, 12000, 8192, 40, 1.8, True, 0.6, 1.46),
        (3, 15000, 8192, 50, 2.0, True, 0.7, 1.83),
        (5, 20000, 8192, 60, 2.5, True, 0.8, 2.44),
        (0, 10000, 32768, 10, 1.0, False, 0.1, 0.31),
        (0, 20000, 32768, 20, 1.0, False, 0.2, 0.61),
        (0, 25000, 32768, 30, 1.2, True, 0.3, 0.76),
        (1, 35000, 32768, 40, 1.5, True, 0.4, 1.07),
        (2, 40000, 32768, 50, 1.8, True, 0.5, 1.22),
        (3, 50000, 32768, 60, 2.0, True, 0.6, 1.53),
        (5, 60000, 32768, 80, 2.5, True, 0.7, 1.83),
        (0, 50000, 131072, 20, 1.0, False, 0.1, 0.38),
        (0, 80000, 131072, 30, 1.0, False, 0.2, 0.61),
        (1, 100000, 131072, 40, 1.2, True, 0.3, 0.76),
        (2, 120000, 131072, 50, 1.5, True, 0.4, 0.91),
        (3, 150000, 131072, 70, 2.0, True, 0.5, 1.14),
        (5, 200000, 131072, 100, 2.5, True, 0.7, 1.53),
        (0, 200000, 262144, 30, 1.0, False, 0.1, 0.76),
        (1, 250000, 262144, 50, 1.2, True, 0.3, 0.95),
        (3, 300000, 262144, 80, 2.0, True, 0.5, 1.14),
    ]

    for overflow, est, cw, msg, scale, has_sum, tcd, bp in configs:
        feats = extract_features(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        label = expert_label(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        X.append(feats)
        y.append(label)
        meta.append((overflow, est, cw, msg))

    for _ in range(400):
        cw = random.choice([8192, 16384, 32768, 65536, 131072, 262144])
        overflow = random.randint(0, 8)
        est = random.randint(500, cw * 2)
        msg = random.randint(1, 100)
        scale = random.uniform(0.8, 3.0)
        has_sum = random.random() > 0.5
        tcd = random.uniform(0, 1)
        bp = est / (cw * 0.6) if cw > 0 else 1.0
        feats = extract_features(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        label = expert_label(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        X.append(feats)
        y.append(label)
        meta.append((overflow, est, cw, msg))

    for _ in range(100):
        cw = random.choice([8192, 16384])
        overflow = random.randint(3, 8)
        est = random.randint(cw, cw * 2)
        msg = random.randint(40, 100)
        scale = random.uniform(1.5, 3.0)
        has_sum = True
        tcd = random.uniform(0.5, 1)
        bp = est / (cw * 0.6)
        feats = extract_features(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        label = expert_label(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        X.append(feats)
        y.append(label)
        meta.append((overflow, est, cw, msg))

    for _ in range(100):
        cw = random.choice([131072, 262144])
        overflow = 0
        est = random.randint(500, int(cw * 0.5))
        msg = random.randint(1, 30)
        scale = random.uniform(0.9, 1.2)
        has_sum = random.random() > 0.5
        tcd = random.uniform(0, 0.3)
        bp = est / (cw * 0.6)
        feats = extract_features(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        label = expert_label(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        X.append(feats)
        y.append(label)
        meta.append((overflow, est, cw, msg))

    return np.array(X), np.array(y), meta


def main():
    X, y, meta = generate_dataset()

    print(f"数据集: {len(X)} 样本, {X.shape[1]} 特征")
    for cls in range(4):
        count = sum(y == cls)
        print(f"  类{cls}: {count} ({count / len(y) * 100:.1f}%)")

    model = LogisticRegression(
        C=1.0, max_iter=2000, solver="lbfgs", random_state=42
    )
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练集准确率: {train_acc * 100:.2f}%")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折CV准确率: {cv_scores.mean() * 100:.2f}% ± {cv_scores.std() * 100:.2f}%")

    print("\n特征权重:")
    feat_names = [
        "overflow", "est_tokens", "scale_ratio", "ctx_window",
        "msg_count", "has_summary", "tool_density", "budget_pressure",
    ]
    for i, name in enumerate(feat_names):
        vals = [model.coef_[c][i] for c in range(4)]
        print(f"  {name:15s}: {[f'{v:+.3f}' for v in vals]}")

    key_cases = [
        (0, 1000, 8192, 5, 1.0, False, 0.1, 0.12, "小上下文+少消息"),
        (0, 50000, 131072, 20, 1.0, False, 0.1, 0.38, "大窗口+低压力"),
        (1, 9000, 8192, 25, 1.2, False, 0.4, 1.1, "超窗1次+小窗口"),
        (2, 12000, 8192, 40, 1.8, True, 0.6, 1.46, "超窗2次+高压力"),
        (3, 15000, 8192, 50, 2.0, True, 0.7, 1.83, "超窗3次"),
        (5, 20000, 8192, 60, 2.5, True, 0.8, 2.44, "超窗5次→紧急"),
        (0, 25000, 32768, 30, 1.2, True, 0.3, 0.76, "中等窗口+正常"),
        (3, 50000, 32768, 60, 2.0, True, 0.6, 1.53, "中等窗口+超窗3次"),
        (5, 60000, 32768, 80, 2.5, True, 0.7, 1.83, "中等窗口+超窗5次"),
        (0, 80000, 131072, 30, 1.0, False, 0.2, 0.61, "大窗口+正常"),
        (1, 100000, 131072, 40, 1.2, True, 0.3, 0.76, "大窗口+超窗1次"),
        (3, 150000, 131072, 70, 2.0, True, 0.5, 1.14, "大窗口+超窗3次"),
        (5, 200000, 131072, 100, 2.5, True, 0.7, 1.53, "大窗口+超窗5次"),
    ]
    print("\n关键用例验证:")
    correct = 0
    for case in key_cases:
        overflow, est, cw, msg, scale, has_sum, tcd, bp, desc = case
        feats = extract_features(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        pred = model.predict([feats])[0]
        probs = model.predict_proba([feats])[0]
        expected = expert_label(overflow, est, cw, msg, scale, has_sum, tcd, bp)
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} [{probs[pred]:.3f}] {desc}: overflow={overflow} cw={cw} msg={msg} → {pred} (期望 {expected})")
    print(f"  {correct}/{len(key_cases)} 正确")

    output = {
        "weights": model.coef_.tolist(),
        "bias": model.intercept_.tolist(),
        "feature_names": feat_names,
        "classes": [0, 1, 2, 3],
        "class_names": ["温和", "标准", "激进", "紧急"],
        "params": {
            "0": {"decay": 0.85, "keep": 0.35, "budget": 0.7, "summary": 0.25},
            "1": {"decay": 0.7, "keep": 0.25, "budget": 0.6, "summary": 0.2},
            "2": {"decay": 0.5, "keep": 0.15, "budget": 0.4, "summary": 0.15},
            "3": {"decay": 0.3, "keep": 0.1, "budget": 0.25, "summary": 0.1},
        },
        "train_accuracy": train_acc,
        "cv_accuracy": cv_scores.mean(),
        "cv_std": cv_scores.std(),
        "n_samples": len(X),
        "n_features": X.shape[1],
    }
    with open("compaction_strategy_model.json", "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n模型已保存到 compaction_strategy_model.json")


if __name__ == "__main__":
    main()