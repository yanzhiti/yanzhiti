"""
记忆检索权重模型 — 逻辑回归（8特征）

替代 memory.ts:62-64 的固定权重 W_RELEVANCE=0.55 / W_IMPORTANCE=0.25 / W_RECENCY=0.2

不同记忆类别应有不同权重组合：
- preference: 偏好不变，relevance最重要，recency不重要
- skill: 技能有高低，relevance+importance重要
- fact: 事实可能过时，relevance最重要，recency中等
- experience: 经验会过时，recency更重要
- other: 均匀权重

合成数据策略：模拟不同类别×分项组合，用专家规则生成"应该被选中"标签。
"""

import json
import random
import math
from pathlib import Path
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
import numpy as np

random.seed(42)
np.random.seed(42)

CATEGORIES = ["preference", "skill", "fact", "experience", "other"]
CATEGORY_TO_NORM = {c: i / 4.0 for i, c in enumerate(CATEGORIES)}

CATEGORY_WEIGHTS = {
    "preference": {"relevance": 0.70, "importance": 0.20, "recency": 0.10},
    "skill":       {"relevance": 0.50, "importance": 0.40, "recency": 0.10},
    "fact":        {"relevance": 0.60, "importance": 0.20, "recency": 0.20},
    "experience":  {"relevance": 0.40, "importance": 0.20, "recency": 0.40},
    "other":       {"relevance": 0.34, "importance": 0.33, "recency": 0.33},
}


def expert_score(relevance, importance, recency, category):
    w = CATEGORY_WEIGHTS[category]
    return w["relevance"] * relevance + w["importance"] * importance + w["recency"] * recency


def extract_features(relevance, importance, recency, category):
    cat_norm = CATEGORY_TO_NORM[category]
    return [
        relevance,
        importance,
        recency,
        cat_norm,
        relevance * importance,
        relevance * recency,
        cat_norm * relevance,
        cat_norm * recency,
    ]


def generate_data(n=2000):
    X, y = [], []
    for _ in range(n):
        category = random.choice(CATEGORIES)
        relevance = random.uniform(0, 1)
        importance = random.uniform(0, 1)
        recency = random.uniform(0, 1)

        if random.random() < 0.05:
            relevance = random.uniform(0.85, 1.0)
            importance = random.uniform(0.7, 1.0)
            recency = random.uniform(0.7, 1.0)

        if random.random() < 0.05:
            relevance = random.uniform(0, 0.15)
            importance = random.uniform(0, 0.2)
            recency = random.uniform(0, 0.15)

        score = expert_score(relevance, importance, recency, category)
        noise = random.gauss(0, 0.04)
        score_noisy = max(0, min(1, score + noise))

        threshold = 0.45
        label = 1 if score_noisy >= threshold else 0

        X.append(extract_features(relevance, importance, recency, category))
        y.append(label)

    return np.array(X), np.array(y)


def main():
    X, y = generate_data(2000)
    print(f"样本数: {len(X)}, 正样本: {sum(y)}, 负样本: {len(y) - sum(y)}")

    model = LogisticRegression(max_iter=2000, C=1.0, random_state=42)
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"训练准确率: {train_acc:.4f}")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折CV准确率: {cv_scores.mean():.4f} ± {cv_scores.std():.4f}")

    feature_names = [
        "relevance", "importance", "recency", "category_norm",
        "relevance_x_importance", "relevance_x_recency",
        "category_x_relevance", "category_x_recency",
    ]
    print("\n特征权重:")
    for name, coef in zip(feature_names, model.coef_[0]):
        print(f"  {name:30s}: {coef:+.6f}")
    print(f"  {'bias':30s}: {model.intercept_[0]:+.6f}")

    test_cases = [
        ("preference高相关", 0.9, 0.3, 0.1, "preference", 1),
        ("preference低相关", 0.2, 0.9, 0.9, "preference", 0),
        ("skill高相关高重要", 0.8, 0.9, 0.1, "skill", 1),
        ("skill低相关", 0.2, 0.5, 0.5, "skill", 0),
        ("experience高新鲜", 0.5, 0.3, 0.9, "experience", 1),
        ("experience低新鲜", 0.5, 0.3, 0.1, "experience", 0),
        ("fact高相关", 0.9, 0.3, 0.2, "fact", 1),
        ("fact低相关", 0.2, 0.3, 0.9, "fact", 0),
        ("other均匀", 0.5, 0.5, 0.5, "other", 1),
        ("other全低", 0.1, 0.1, 0.1, "other", 0),
    ]

    print("\n关键用例验证:")
    correct = 0
    for name, rel, imp, rec, cat, expected in test_cases:
        feats = extract_features(rel, imp, rec, cat)
        prob = model.predict_proba([feats])[0][1]
        pred = 1 if prob >= 0.5 else 0
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} {name:25s}: prob={prob:.4f} pred={pred} expected={expected}")
    print(f"\n关键用例: {correct}/{len(test_cases)} 正确")

    weights = {
        "weights": model.coef_[0].tolist(),
        "bias": float(model.intercept_[0]),
        "featureNames": feature_names,
        "nFeatures": 8,
        "trainAccuracy": float(train_acc),
        "cvAccuracy": float(cv_scores.mean()),
        "cvStd": float(cv_scores.std()),
        "nSamples": len(X),
    }

    out_path = Path(__file__).parent / "memory_weight_model.json"
    out_path.write_text(json.dumps(weights, indent=2), encoding="utf-8")
    print(f"\n模型已保存: {out_path}")


if __name__ == "__main__":
    main()