"""
Agent 能力评估维度权重模型 — 线性回归（5特征→5输出，softmax 归一化）

替代 agent-competence.ts:183-189 的固定 DIMENSION_WEIGHTS = {0.25, 0.25, 0.15, 0.15, 0.20}。

模型学习上下文感知的权重：
- 工具失败率高 → 加大 toolSuccess 权重（让 overall 下降更多，更早触发进化）
- 用户负反馈多 → 加大 userSatisfaction 权重
- 压缩丢失多 → 加大 compactionRobustness 权重
- 兜底率高 → 加大 independence 权重
- 自愈率高 → 加大 selfHeal 权重（自愈是亮点，应该拉高 overall）
- 一切正常 → 用默认均衡权重
"""

import json
import os
import numpy as np

RNG = np.random.default_rng(42)

DEFAULT_WEIGHTS = np.array([0.25, 0.25, 0.15, 0.15, 0.20])


def extract_features(tool_fail_rate, user_neg_rate, compaction_loss_rate, fallback_rate, self_heal_rate):
    return [
        tool_fail_rate,
        user_neg_rate,
        compaction_loss_rate,
        fallback_rate,
        self_heal_rate,
    ]


def expert_weights(tool_fail_rate, user_neg_rate, compaction_loss_rate, fallback_rate, self_heal_rate):
    w = DEFAULT_WEIGHTS.copy()
    w[0] += tool_fail_rate * 0.15
    w[1] += user_neg_rate * 0.15
    w[2] += self_heal_rate * 0.10
    w[3] += compaction_loss_rate * 0.15
    w[4] += fallback_rate * 0.15
    total = w.sum()
    return w / total


def generate_data():
    X, y = [], []

    for tf in [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
        for un in [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
            for cl in [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
                for fb in [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
                    for sh in [0.0, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0]:
                        feats = extract_features(tf, un, cl, fb, sh)
                        X.append(feats)
                        y.append(expert_weights(tf, un, cl, fb, sh))

    for _ in range(500):
        tf = float(RNG.uniform(0, 1))
        un = float(RNG.uniform(0, 1))
        cl = float(RNG.uniform(0, 1))
        fb = float(RNG.uniform(0, 1))
        sh = float(RNG.uniform(0, 1))
        feats = extract_features(tf, un, cl, fb, sh)
        X.append(feats)
        y.append(expert_weights(tf, un, cl, fb, sh))

    return np.array(X), np.array(y)


def softmax(z):
    z = z - np.max(z, axis=-1, keepdims=True)
    e = np.exp(z)
    return e / np.sum(e, axis=-1, keepdims=True)


def train_linear_regression(X, y):
    X_b = np.c_[np.ones((len(X), 1)), X]
    W, *_ = np.linalg.lstsq(X_b, y, rcond=None)
    return W


def main():
    X, y = generate_data()
    print(f"训练样本数: {len(X)}")

    W = train_linear_regression(X, y)
    X_b = np.c_[np.ones((len(X), 1)), X]
    y_pred_raw = X_b @ W
    y_pred = np.maximum(y_pred_raw, 0.01)
    y_pred = y_pred / y_pred.sum(axis=-1, keepdims=True)
    mae = np.mean(np.abs(y_pred - y))
    print(f"MAE: {mae:.4f}")

    print("\n关键用例验证:")
    test_cases = [
        (0.0, 0.0, 0.0, 0.0, 0.0, "全正常"),
        (0.5, 0.0, 0.0, 0.0, 0.0, "工具失败50%"),
        (0.0, 0.5, 0.0, 0.0, 0.0, "用户负反馈50%"),
        (0.0, 0.0, 0.5, 0.0, 0.0, "压缩丢失50%"),
        (0.0, 0.0, 0.0, 0.5, 0.0, "兜底50%"),
        (0.0, 0.0, 0.0, 0.0, 0.5, "自愈50%"),
        (0.7, 0.3, 0.0, 0.0, 0.0, "工具失败70%+负反馈30%"),
        (0.3, 0.3, 0.3, 0.3, 0.3, "全维度30%"),
    ]
    passed = 0
    for tf, un, cl, fb, sh, desc in test_cases:
        feats = extract_features(tf, un, cl, fb, sh)
        feats_b = [1.0] + feats
        pred_raw = np.array([sum(W[j, i] * feats_b[j] for j in range(len(feats_b))) for i in range(5)])
        pred = np.maximum(pred_raw, 0.01)
        pred = pred / pred.sum()
        exp = expert_weights(tf, un, cl, fb, sh)
        ok = np.allclose(pred, exp, atol=0.02)
        if ok:
            passed += 1
        status = "✓" if ok else "✗"
        print(f"  {status} {desc}: pred={[f'{x:.3f}' for x in pred]}")
        print(f"    exp= {[f'{x:.3f}' for x in exp]}")
    print(f"\n关键用例: {passed}/{len(test_cases)}")

    model = {
        "weights": [[float(W[j, i]) for j in range(W.shape[0])] for i in range(5)],
        "features": ["tool_fail_rate", "user_neg_rate", "compaction_loss_rate", "fallback_rate", "self_heal_rate"],
        "mae": float(mae),
    }

    out_path = os.path.join(os.path.dirname(__file__), "competence_weight_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")


if __name__ == "__main__":
    main()