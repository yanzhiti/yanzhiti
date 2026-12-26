"""
自适应切换置信度模型训练脚本

替代 agent-adaptive-switch.ts:138-142 的硬编码加权：
  score = toolSuccess * 0.4 + userRating * 0.35 + (1 - failureDensity * 0.3) * 0.25

用逻辑回归学习最优权重组合，加入交互特征捕捉非线性关系：
- 工具成功率高但失败密度也高 → 系统性短板，应更倾向 fallback
- 样本数少 → 评估不可靠，应更保守

特征：
  1. tool_success_rate: 工具成功率
  2. user_rating_rate: 用户评分率
  3. failure_density: 失败密度
  4. sample_size_norm: 样本数（归一化）
  5. tool_x_rating: 工具成功率×用户评分率（交互）
  6. failure_x_sample: 失败密度×样本充足度（交互）
  7. has_enough_samples: 样本数 >= 5
  8. one_minus_failure: 1 - failureDensity * 0.3（原第三分量）

标签：0=local（高置信度），1=fallback（低置信度）
"""

import json
import random
import os
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import cross_val_score, StratifiedKFold
import numpy as np

random.seed(42)

CONFIDENCE_THRESHOLD = 0.35
FAILURE_DENSITY_PENALTY = 0.3


def original_score(tool_success, user_rating, failure_density):
    return max(0, min(1,
        tool_success * 0.4
        + user_rating * 0.35
        + (1 - failure_density * FAILURE_DENSITY_PENALTY) * 0.25
    ))


def extract_features(tool_success, user_rating, failure_density, sample_size):
    sample_norm = min(sample_size, 100) / 100.0
    return [
        tool_success,
        user_rating,
        failure_density,
        sample_norm,
        tool_success * user_rating,
        failure_density * sample_norm,
        1.0 if sample_size >= 5 else 0.0,
        1 - failure_density * FAILURE_DENSITY_PENALTY,
    ]


def generate_samples():
    samples = []

    for _ in range(800):
        tool_success = random.uniform(0, 1)
        user_rating = random.uniform(0, 1)
        failure_density = random.uniform(0, 1)
        sample_size = random.randint(0, 100)

        if sample_size < 5:
            score = 0.5
        else:
            score = original_score(tool_success, user_rating, failure_density)

        label = 0 if score >= CONFIDENCE_THRESHOLD else 1
        feats = extract_features(tool_success, user_rating, failure_density, sample_size)
        samples.append((feats, label, score))

    for _ in range(200):
        tool_success = random.uniform(0.8, 1.0)
        user_rating = random.uniform(0.8, 1.0)
        failure_density = random.uniform(0, 0.2)
        sample_size = random.randint(20, 100)
        feats = extract_features(tool_success, user_rating, failure_density, sample_size)
        samples.append((feats, 0, original_score(tool_success, user_rating, failure_density)))

    for _ in range(200):
        tool_success = random.uniform(0, 0.4)
        user_rating = random.uniform(0, 0.5)
        failure_density = random.uniform(0.5, 1.0)
        sample_size = random.randint(10, 100)
        feats = extract_features(tool_success, user_rating, failure_density, sample_size)
        samples.append((feats, 1, original_score(tool_success, user_rating, failure_density)))

    for _ in range(200):
        tool_success = random.uniform(0.7, 1.0)
        user_rating = random.uniform(0.7, 1.0)
        failure_density = random.uniform(0.6, 1.0)
        sample_size = random.randint(20, 100)
        score = original_score(tool_success, user_rating, failure_density)
        label = 0 if score >= CONFIDENCE_THRESHOLD else 1
        feats = extract_features(tool_success, user_rating, failure_density, sample_size)
        samples.append((feats, label, score))

    for _ in range(200):
        tool_success = random.uniform(0.3, 0.7)
        user_rating = random.uniform(0.3, 0.7)
        failure_density = random.uniform(0.2, 0.5)
        sample_size = random.randint(5, 30)
        score = original_score(tool_success, user_rating, failure_density)
        label = 0 if score >= CONFIDENCE_THRESHOLD else 1
        feats = extract_features(tool_success, user_rating, failure_density, sample_size)
        samples.append((feats, label, score))

    return samples


def main():
    print("=" * 60)
    print("自适应切换置信度模型训练")
    print("=" * 60)

    samples = generate_samples()
    print(f"\n训练样本: {len(samples)} 个")

    X = np.array([s[0] for s in samples])
    y = np.array([s[1] for s in samples])

    print(f"local (高置信度): {(y==0).sum()} ({(y==0).mean()*100:.1f}%)")
    print(f"fallback (低置信度): {(y==1).sum()} ({(y==1).mean()*100:.1f}%)")

    feature_names = [
        "tool_success_rate", "user_rating_rate", "failure_density", "sample_size_norm",
        "tool_x_rating", "failure_x_sample", "has_enough_samples", "one_minus_failure",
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

    print("\n关键测试用例:")
    test_cases = [
        (0.9, 0.9, 0.05, 50, "高成功率+低失败密度→local"),
        (0.3, 0.3, 0.7, 30, "低成功率+高失败密度→fallback"),
        (0.5, 0.5, 0.0, 10, "中等成功率+无失败密度→local"),
        (0.8, 0.8, 0.8, 50, "高成功率但高失败密度→交互测试"),
        (0.6, 0.6, 0.3, 8, "边界情况→接近阈值"),
        (0.5, 0.5, 0.0, 3, "样本不足→中性→local"),
        (0.95, 0.95, 0.0, 100, "完美表现→local"),
        (0.1, 0.1, 0.9, 50, "极差表现→fallback"),
        (0.7, 0.5, 0.4, 20, "中等偏上→local"),
        (0.4, 0.6, 0.5, 15, "中等偏下→fallback"),
    ]
    correct = 0
    for tool_s, user_r, fail_d, n, desc in test_cases:
        feats = extract_features(tool_s, user_r, fail_d, n)
        pred = model.predict([feats])[0]
        prob = model.predict_proba([feats])[0][1]
        if n < 5:
            expected_score = 0.5
        else:
            expected_score = original_score(tool_s, user_r, fail_d)
        expected = 0 if expected_score >= CONFIDENCE_THRESHOLD else 1
        mark = "✓" if pred == expected else "✗"
        decision = "local" if pred == 0 else "fallback"
        print(f"  {mark} score={expected_score:.3f} → {decision} (prob={prob:.3f}) — {desc}")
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
        },
    }

    out_path = os.path.join(os.path.dirname(__file__), "adaptive_confidence_model.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"\n模型已保存到 {out_path}")


if __name__ == "__main__":
    main()