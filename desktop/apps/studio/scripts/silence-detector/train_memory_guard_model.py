"""
内存看门狗预检模型 — 逻辑回归（8特征）

替代 model-memory-guard.ts 的硬编码阈值决策：
  required = sizeBytes + clamp(sizeBytes * 0.25, 512MiB, 2GiB)
  allow = required <= freeBytes * 0.85

小模型优势：
- 考虑加载后剩余内存（当前只看比例，不看绝对值）
- 考虑模型大小与总内存的关系（当前只看空闲）
- 考虑系统规模（小系统需要更保守）
"""

import json
import random
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold

random.seed(42)
np.random.seed(42)

GIB = 1024 ** 3


def extract_features(model_size_gib: float, free_gib: float, total_gib: float) -> list:
    overhead = min(2.0, max(0.5, model_size_gib * 0.25))
    required = model_size_gib + overhead
    free_after = free_gib - required
    usage_ratio = (required / free_gib) if free_gib > 0 else 99.0
    model_to_total = (model_size_gib / total_gib) if total_gib > 0 else 1.0
    return [
        min(model_size_gib, 50) / 50.0,
        max(-1.0, min(free_after, 32.0)) / 32.0,
        min(usage_ratio, 2.0) / 2.0,
        min(model_to_total, 1.5) / 1.5,
        1.0 if abs(free_after) < 2.0 else 0.0,
        min(free_gib, 64) / 64.0,
        min(total_gib, 128) / 128.0,
        1.0 if model_size_gib > 10 else 0.0,
    ]


def expert_label(model_size_gib: float, free_gib: float, total_gib: float) -> int:
    overhead = min(2.0, max(0.5, model_size_gib * 0.25))
    required = model_size_gib + overhead
    free_after = free_gib - required

    if required > free_gib * 0.85:
        return 0

    if free_after < 1.0:
        return 0

    if model_size_gib > total_gib * 0.95:
        return 0

    return 1


def generate_dataset():
    configs = [
        (8, 8, 16), (16, 16, 32), (32, 32, 64), (64, 64, 128),
        (16, 8, 16), (32, 16, 32), (64, 32, 64), (128, 64, 128),
        (8, 4, 8), (16, 4, 8), (32, 8, 16),
        (8, 12, 16), (16, 24, 32), (32, 48, 64),
        (32, 4, 16), (64, 8, 32), (128, 16, 64),
        (16, 14, 16), (32, 28, 32), (64, 56, 64),
        (8, 1, 8), (16, 2, 16), (32, 4, 32),
        (4, 4, 8), (4, 2, 4), (2, 2, 4),
        (48, 16, 64), (48, 32, 64), (48, 48, 64),
        (24, 8, 32), (24, 16, 32), (24, 24, 32),
        (12, 6, 16), (12, 10, 16), (12, 12, 16),
        (6, 3, 8), (6, 5, 8), (6, 6, 8),
        (40, 20, 64), (40, 40, 64), (40, 56, 64),
        (20, 10, 32), (20, 20, 32), (20, 28, 32),
        (3, 1, 4), (3, 2, 4), (3, 3, 4),
        (1, 0.5, 4), (1, 1, 4), (1, 2, 4), (1, 3, 4),
        (0.5, 0.25, 4), (0.5, 0.5, 4), (0.5, 1, 4), (0.5, 2, 4),
        (0.1, 0.05, 4), (0.1, 0.5, 4), (0.1, 1, 4), (0.1, 3, 4),
        (45, 10, 64), (45, 20, 64), (45, 30, 64),
        (35, 8, 64), (35, 16, 64), (35, 32, 64),
        (25, 4, 32), (25, 8, 32), (25, 16, 32),
        (15, 2, 16), (15, 4, 16), (15, 8, 16),
        (10, 1, 16), (10, 2, 16), (10, 4, 16), (10, 8, 16),
        (5, 1, 8), (5, 2, 8), (5, 4, 8), (5, 6, 8),
        (30, 10, 32), (30, 15, 32), (30, 20, 32), (30, 25, 32),
        (50, 20, 64), (50, 30, 64), (50, 40, 64), (50, 50, 64),
        (70, 30, 128), (70, 50, 128), (70, 80, 128), (70, 100, 128),
        (100, 50, 128), (100, 80, 128), (100, 100, 128),
        (8, 6, 16), (8, 7, 16), (8, 8, 16),
        (4, 3, 8), (4, 4, 8), (4, 6, 8),
        (2, 1, 4), (2, 1.5, 4), (2, 2, 4), (2, 3, 4),
        (18, 12, 32), (18, 16, 32), (18, 20, 32), (18, 24, 32),
        (22, 14, 32), (22, 18, 32), (22, 22, 32), (22, 26, 32),
        (36, 20, 64), (36, 30, 64), (36, 40, 64), (36, 50, 64),
        (42, 25, 64), (42, 35, 64), (42, 45, 64), (42, 55, 64),
    ]

    X, y, meta = [], [], []
    for total, free, model in configs:
        if free > total:
            continue
        feats = extract_features(model, free, total)
        label = expert_label(model, free, total)
        X.append(feats)
        y.append(label)
        meta.append((model, free, total))

    for _ in range(300):
        total = random.choice([4, 8, 16, 32, 64, 128])
        free = random.uniform(0.1, total)
        model = random.uniform(0.05, min(total * 1.2, 60))
        feats = extract_features(model, free, total)
        label = expert_label(model, free, total)
        X.append(feats)
        y.append(label)
        meta.append((model, free, total))

    for _ in range(100):
        total = random.choice([8, 16, 32])
        free = random.uniform(0.5, total * 0.9)
        model = random.uniform(0.1, 3)
        feats = extract_features(model, free, total)
        label = expert_label(model, free, total)
        X.append(feats)
        y.append(label)
        meta.append((model, free, total))

    for _ in range(100):
        total = random.choice([32, 64, 128])
        free = random.uniform(total * 0.3, total * 0.8)
        model = random.uniform(15, 50)
        feats = extract_features(model, free, total)
        label = expert_label(model, free, total)
        X.append(feats)
        y.append(label)
        meta.append((model, free, total))

    return np.array(X), np.array(y), meta


def main():
    X, y, meta = generate_dataset()

    print(f"数据集: {len(X)} 样本, {X.shape[1]} 特征")
    print(f"  允许 (1): {sum(y == 1)} ({sum(y == 1) / len(y) * 100:.1f}%)")
    print(f"  拒绝 (0): {sum(y == 0)} ({sum(y == 0) / len(y) * 100:.1f}%)")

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
        "model_size", "free_after", "usage_ratio", "model_to_total",
        "is_tight", "free_mem", "total_mem", "is_large",
    ]
    for name, w in zip(feat_names, model.coef_[0]):
        print(f"  {name:15s}: {w:+.4f}")
    print(f"  {'bias':15s}: {model.intercept_[0]:+.4f}")

    key_cases = [
        (1, 8, 16, "小模型+大内存"),
        (7, 8, 16, "中等模型+空闲不够85%"),
        (8, 8, 16, "模型=空闲→拒绝"),
        (15, 8, 16, "大模型+小内存"),
        (0.5, 2, 4, "极小模型+小系统"),
        (3, 1, 4, "大模型+极小空闲"),
        (20, 24, 32, "大模型+边界内存"),
        (28, 16, 32, "大模型+不够内存"),
        (45, 56, 64, "大模型+大系统"),
        (55, 50, 64, "超大模型+不够"),
        (10, 12, 16, "加载后剩余不足"),
        (5, 7, 8, "中等模型+小系统"),
        (30, 28, 32, "接近系统极限"),
        (2, 10, 16, "小模型+大量空闲"),
        (0.1, 0.5, 4, "微小模型+极小空闲"),
        (4, 6, 8, "半数模型+足够空闲"),
        (12, 14, 16, "大模型+小系统边界"),
        (8, 10, 16, "中等模型+边界"),
        (25, 30, 32, "大模型接近极限"),
        (35, 45, 64, "大模型+大系统足够"),
    ]
    print("\n关键用例验证:")
    correct = 0
    for msize, free, total, desc in key_cases:
        feats = extract_features(msize, free, total)
        pred = model.predict([feats])[0]
        prob = model.predict_proba([feats])[0][1]
        expected = expert_label(msize, free, total)
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} [{prob:.3f}] {desc}: model={msize}G free={free}G total={total}G → {pred} (期望 {expected})")
    print(f"  {correct}/{len(key_cases)} 正确")

    output = {
        "weights": model.coef_[0].tolist(),
        "bias": model.intercept_[0].tolist(),
        "feature_names": feat_names,
        "train_accuracy": train_acc,
        "cv_accuracy": cv_scores.mean(),
        "cv_std": cv_scores.std(),
        "n_samples": len(X),
        "n_features": X.shape[1],
    }
    with open("memory_guard_model.json", "w") as f:
        json.dump(output, f, indent=2)
    print(f"\n模型已保存到 memory_guard_model.json")


if __name__ == "__main__":
    main()