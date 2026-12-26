"""
Agent 进化触发决策模型 — 逻辑回归（8特征→1输出）

替代 agent-evolve.ts:204-212 的多个 OR 条件：
  pairs >= 50 || streak >= 5 || failures >= 5

模型学习信号交互：
- 能力下降 + 兜底数据积累 → 更早触发（pairs≥30 而非 50）
- 连续低置信 + 工具失败 → 组合信号更早触发（streak≥3 && failures≥3）
- 距上次进化越久 → 信号阈值越宽松
- 能力评分极低（<0.2）→ 即使无其他信号也触发
"""

import json
import os
import numpy as np

RNG = np.random.default_rng(42)


def extract_features(pairs, streak, failures, competence, declining, hours_since, skill_count):
    is_dec = 1.0 if declining else 0.0
    return [
        1.0 if pairs >= 50 else 0.0,
        1.0 if streak >= 5 else 0.0,
        1.0 if failures >= 5 else 0.0,
        is_dec if competence < 0.4 else 0.0,
        is_dec if pairs >= 35 else 0.0,
        1.0 if streak >= 4 and failures >= 4 else 0.0,
        1.0 if competence < 0.15 else 0.0,
        1.0 if hours_since >= 36 and pairs >= 30 else 0.0,
        1.0 if hours_since >= 36 and streak >= 4 else 0.0,
        1.0 if hours_since >= 36 and failures >= 4 else 0.0,
    ]


def should_evolve_expert(pairs, streak, failures, competence, declining, hours_since, skill_count):
    if pairs >= 50:
        return True
    if streak >= 5:
        return True
    if failures >= 5:
        return True
    if declining and competence < 0.4:
        return True
    if declining and pairs >= 35:
        return True
    if streak >= 4 and failures >= 4:
        return True
    if competence < 0.15:
        return True
    if hours_since >= 36 and (pairs >= 30 or streak >= 4 or failures >= 4):
        return True
    return False


def generate_data():
    X_pos, y_pos = [], []
    X_neg, y_neg = [], []

    for pairs in [0, 10, 20, 30, 35, 40, 45, 50, 60, 80, 100]:
        for streak in [0, 1, 2, 3, 4, 5, 6, 8, 10]:
            for failures in [0, 1, 2, 3, 4, 5, 6, 8, 10]:
                for competence in [0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]:
                    for declining in [True, False]:
                        for hours in [0, 6, 12, 24, 36, 48]:
                            for skills in [0, 5, 10, 15, 20]:
                                label = should_evolve_expert(pairs, streak, failures, competence, declining, hours, skills)
                                feats = extract_features(pairs, streak, failures, competence, declining, hours, skills)
                                if label:
                                    X_pos.append(feats)
                                    y_pos.append(1.0)
                                else:
                                    X_neg.append(feats)
                                    y_neg.append(0.0)

    for _ in range(2000):
        pairs = int(RNG.integers(0, 120))
        streak = int(RNG.integers(0, 12))
        failures = int(RNG.integers(0, 12))
        competence = float(RNG.uniform(0.0, 1.0))
        declining = bool(RNG.random() < 0.3)
        hours = float(RNG.uniform(0, 60))
        skills = int(RNG.integers(0, 25))
        label = should_evolve_expert(pairs, streak, failures, competence, declining, hours, skills)
        feats = extract_features(pairs, streak, failures, competence, declining, hours, skills)
        if label:
            X_pos.append(feats)
            y_pos.append(1.0)
        else:
            X_neg.append(feats)
            y_neg.append(0.0)

    n_pos = len(X_pos)
    n_neg = len(X_neg)
    n_sample = min(n_pos, n_neg)
    pos_idx = RNG.choice(n_pos, size=n_sample, replace=False)
    X = [X_pos[i] for i in pos_idx] + X_neg
    y = [y_pos[i] for i in pos_idx] + y_neg

    shuffle_idx = RNG.permutation(len(X))
    X = [X[i] for i in shuffle_idx]
    y = [y[i] for i in shuffle_idx]

    return np.array(X), np.array(y)


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -500, 500)))


def train_logistic_regression(X, y, lr=0.1, epochs=3000):
    X_b = np.c_[np.ones((len(X), 1)), X]
    w = np.zeros(X_b.shape[1])
    for _ in range(epochs):
        pred = sigmoid(X_b @ w)
        grad = X_b.T @ (pred - y) / len(y)
        w -= lr * grad
    return w


def main():
    X, y = generate_data()
    print(f"训练样本数: {len(X)}, 正样本: {int(y.sum())}, 负样本: {int(len(y) - y.sum())}")

    w = train_logistic_regression(X, y)
    X_b = np.c_[np.ones((len(X), 1)), X]
    preds = sigmoid(X_b @ w)
    binary_preds = (preds >= 0.5).astype(float)
    accuracy = np.mean(binary_preds == y)
    print(f"准确率: {accuracy:.4f}")

    tp = int(np.sum((binary_preds == 1) & (y == 1)))
    fp = int(np.sum((binary_preds == 1) & (y == 0)))
    fn = int(np.sum((binary_preds == 0) & (y == 1)))
    tn = int(np.sum((binary_preds == 0) & (y == 0)))
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0
    print(f"Precision: {precision:.4f}, Recall: {recall:.4f}, F1: {f1:.4f}")

    print("\n关键用例验证:")
    test_cases = [
        (50, 0, 0, 0.8, False, 0, 0, "兜底≥50"),
        (0, 5, 0, 0.8, False, 0, 0, "连续低置信≥5"),
        (0, 0, 5, 0.8, False, 0, 0, "工具失败≥5"),
        (0, 0, 0, 0.3, True, 0, 0, "能力下降<0.4"),
        (30, 0, 0, 0.5, True, 0, 0, "下降+兜底30（不够）"),
        (35, 0, 0, 0.5, True, 0, 0, "下降+兜底35（交互）"),
        (0, 4, 4, 0.8, False, 0, 0, "streak4+fail4（交互）"),
        (0, 0, 0, 0.1, False, 0, 0, "能力极低<0.15"),
        (30, 0, 0, 0.8, False, 36, 0, "36h+兜底30（时间交互）"),
        (10, 2, 2, 0.7, False, 6, 5, "弱信号不触发"),
        (0, 0, 0, 0.9, False, 0, 10, "全正常不触发"),
        (40, 4, 0, 0.6, False, 12, 8, "中等信号不触发"),
        (45, 0, 0, 0.8, False, 0, 0, "兜底45不触发"),
        (0, 3, 3, 0.8, False, 0, 0, "streak3+fail3不触发"),
        (20, 0, 0, 0.8, False, 24, 0, "24h+兜底20不触发"),
    ]
    passed = 0
    for pairs, streak, failures, comp, dec, hours, skills, desc in test_cases:
        feats = extract_features(pairs, streak, failures, comp, dec, hours, skills)
        feats_b = [1.0] + feats
        pred = sigmoid(sum(wi * fi for wi, fi in zip(w, feats_b)))
        pred_label = pred >= 0.5
        exp_label = should_evolve_expert(pairs, streak, failures, comp, dec, hours, skills)
        ok = pred_label == exp_label
        if ok:
            passed += 1
        status = "✓" if ok else "✗"
        print(f"  {status} {desc}: pred={pred:.3f} label={pred_label} exp={exp_label}")
    print(f"\n关键用例: {passed}/{len(test_cases)}")

    model = {
        "weights": list(w[1:]),
        "bias": float(w[0]),
        "features": [
            "pairs_ge_50", "streak_ge_5", "failures_ge_5",
            "declining_and_comp_lt_04", "declining_and_pairs_ge_35",
            "streak_ge_4_and_failures_ge_4", "comp_lt_015",
            "time_ge_36_and_pairs_ge_30", "time_ge_36_and_streak_ge_4",
            "time_ge_36_and_failures_ge_4"
        ],
        "accuracy": float(accuracy),
        "f1": float(f1),
    }

    out_path = os.path.join(os.path.dirname(__file__), "evolution_trigger_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")


if __name__ == "__main__":
    main()