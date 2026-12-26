"""
训练技能挖掘阈值自适应模型 — 线性回归（8特征→2输出）

替代 agent-skill-mining.ts 的固定阈值：
  MIN_SUPPORT = 3        → 自适应 min_support（2~6）
  MIN_CONFIDENCE = 0.6   → 自适应 min_confidence（0.50~0.75）

互斥 regime 特征 + 叠加特征：
  1. bias = 1
  2. regime_lenient = 1 if total<=2 OR comp<=0.3（宽松：少量数据或挣扎）
  3. regime_very_strict = 1 if total>=100 AND comp>=0.7 AND skills>=10
  4. regime_strict = 1 if (total>=100 AND comp>=0.7) OR skills>=10，且非 very_strict
  5. is_high_failure = 1 if fail_rate>=0.3（叠加：更严格）
  6. is_intent_rich = 1 if intent>=30（叠加：更严格）
  7. competence_norm = comp（连续微调）
  8. total_traces_norm = min(1, log(1+total)/log(1+200))（连续微调）
"""
import json
import math
import random
import os

import numpy as np


def extract_features(total_traces, existing_skills, competence, intent_traces, failure_rate):
    is_lenient = (total_traces <= 2) or (competence <= 0.3)
    is_very_strict = (total_traces >= 100 and competence >= 0.7 and existing_skills >= 10)
    is_strict = ((total_traces >= 100 and competence >= 0.7) or (existing_skills >= 10)) and not is_very_strict
    is_default = not (is_lenient or is_very_strict or is_strict)

    return [
        1.0,
        1.0 if is_lenient else 0.0,
        1.0 if is_very_strict else 0.0,
        1.0 if is_strict else 0.0,
        1.0 if (is_default and failure_rate >= 0.3) else 0.0,
        1.0 if (is_default and intent_traces >= 30) else 0.0,
    ]


def expert_rules(total_traces, existing_skills, competence, intent_traces, failure_rate):
    ms = 3.0
    mc = 0.60

    if total_traces >= 100 and competence >= 0.7:
        ms = 5.0
        mc = 0.70

    if existing_skills >= 10:
        ms = max(ms, 5.0)
        mc = max(mc, 0.70)

    if competence <= 0.3:
        ms = 2.0
        mc = 0.55

    if failure_rate >= 0.3:
        ms = max(ms, 4.0)
        mc = max(mc, 0.65)

    if intent_traces >= 30:
        ms = max(ms, 4.0)
        mc = max(mc, 0.65)

    if total_traces >= 100 and competence >= 0.7 and existing_skills >= 10:
        ms = 6.0
        mc = 0.72

    if total_traces <= 2:
        ms = 2.0
        mc = 0.55

    return ms, mc


def generate_data(n=500, seed=42):
    random.seed(seed)
    np.random.seed(seed)

    X = []
    y = []

    for _ in range(n):
        total_traces = random.choice([
            0, 1, 2, 3, 5, 8, 10, 15, 20, 30, 50, 80, 100, 150, 200,
            random.randint(0, 200)
        ])
        existing_skills = random.choice([
            0, 1, 2, 3, 5, 7, 10, 12, 15,
            random.randint(0, 15)
        ])
        competence = random.choice([
            0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9,
            round(random.uniform(0.1, 0.9), 2)
        ])
        intent_traces = random.choice([
            0, 1, 2, 3, 5, 8, 10, 20, 30, 50,
            random.randint(0, 50)
        ])
        failure_rate = random.choice([
            0.0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5,
            round(random.uniform(0.0, 0.5), 2)
        ])

        ms, mc = expert_rules(total_traces, existing_skills, competence, intent_traces, failure_rate)

        ms += random.gauss(0, 0.03)
        mc += random.gauss(0, 0.003)

        ms = max(2.0, min(6.0, ms))
        mc = max(0.50, min(0.75, mc))

        f = extract_features(total_traces, existing_skills, competence, intent_traces, failure_rate)
        X.append(f)
        y.append([ms, mc])

    return np.array(X), np.array(y)


def train():
    X, y = generate_data(n=500, seed=42)

    XtX = X.T @ X
    Xty = X.T @ y
    W = np.linalg.solve(XtX, Xty)

    y_pred = X @ W
    mae_support = np.mean(np.abs(y_pred[:, 0] - y[:, 0]))
    mae_conf = np.mean(np.abs(y_pred[:, 1] - y[:, 1]))

    print(f"MAE min_support: {mae_support:.4f}")
    print(f"MAE min_confidence: {mae_conf:.4f}")

    test_cases = [
        (0, 0, 0.5, 0, 0.0, 2.0, 0.55, "无数据"),
        (3, 0, 0.5, 3, 0.0, 3.0, 0.60, "少量数据"),
        (200, 15, 0.8, 50, 0.1, 6.0, 0.72, "健康+大量数据"),
        (100, 5, 0.7, 10, 0.1, 5.0, 0.70, "健康+较多数据"),
        (50, 10, 0.5, 10, 0.1, 5.0, 0.70, "技能多"),
        (20, 2, 0.2, 5, 0.1, 2.0, 0.55, "挣扎"),
        (50, 3, 0.5, 10, 0.4, 4.0, 0.65, "失败率高"),
        (50, 3, 0.5, 30, 0.1, 4.0, 0.65, "意图数据多"),
        (1, 0, 0.3, 0, 0.0, 2.0, 0.55, "极少数据"),
        (200, 15, 0.9, 50, 0.0, 6.0, 0.72, "最健康"),
        (10, 1, 0.4, 3, 0.05, 3.0, 0.60, "一般"),
        (80, 8, 0.6, 20, 0.15, 3.0, 0.60, "中等"),
    ]

    print("\n关键用例验证：")
    pass_count = 0
    for total, skills, comp, intent, fr, exp_ms, exp_mc, label in test_cases:
        f = extract_features(total, skills, comp, intent, fr)
        pred = W.T @ np.array(f)
        pred_ms = max(2.0, min(6.0, pred[0]))
        pred_mc = max(0.50, min(0.75, pred[1]))
        ms_ok = abs(pred_ms - exp_ms) < 0.5
        mc_ok = abs(pred_mc - exp_mc) < 0.05
        ok = ms_ok and mc_ok
        if ok:
            pass_count += 1
        print(f"  {'✓' if ok else '✗'} {label}: pred=({pred_ms:.2f}, {pred_mc:.3f}) exp=({exp_ms}, {exp_mc})")

    print(f"\n关键用例: {pass_count}/{len(test_cases)}")

    model = {
        "weights": W.tolist(),
        "features": [
            "bias",
            "regime_lenient",
            "regime_very_strict",
            "regime_strict",
            "is_high_failure",
            "is_intent_rich",

        ],
        "outputs": ["min_support", "min_confidence"],
        "mae_support": float(mae_support),
        "mae_confidence": float(mae_conf),
    }

    out_path = os.path.join(os.path.dirname(__file__), "skill_mining_threshold_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")

    return W


if __name__ == "__main__":
    train()