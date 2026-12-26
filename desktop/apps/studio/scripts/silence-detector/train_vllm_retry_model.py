"""
vLLM 重试策略模型 — 线性回归（6特征→2输出）

替代 vllm.ts:118-119 的固定 retryTempStep=0.2 + topP=0.95。

模型预测温度步长和 topP，Bun 端用 min(base + step * attempt, max) 应用钳位。
这样线性模型只需学习「不同错误类型用不同步长/topP」，无需拟合 min() 钳位。

专家规则：
- 重复 token：step=0.30（激进升温打破重复），topP=0.97
- 超时错误：step=0.10（超时不是多样性问题，少升温），topP=0.90
- 连接错误：step=0.15（中等），topP=0.92
- 其他错误：step=0.20（标准），topP=0.95
- 后续 attempt：topP 略增（0.01/attempt），step 不变
"""

import json
import os
import numpy as np

RNG = np.random.default_rng(42)
MAX_RETRIES = 6


def extract_features(is_repeat, is_timeout, is_connect, is_other, attempt, base_temp):
    a_norm = attempt / MAX_RETRIES
    b_norm = base_temp / 0.8
    return [
        1.0 if is_repeat else 0.0,
        1.0 if is_timeout else 0.0,
        1.0 if is_connect else 0.0,
        1.0 if is_other else 0.0,
        a_norm,
        b_norm,
    ]


def expert_step(is_repeat, is_timeout, is_connect, is_other):
    if is_repeat:
        return 0.30
    if is_timeout:
        return 0.10
    if is_connect:
        return 0.15
    return 0.20


def expert_topp(is_repeat, is_timeout, is_connect, is_other, attempt):
    if is_repeat:
        return min(0.96 + 0.005 * attempt, 0.98)
    if is_timeout:
        return min(0.88 + 0.005 * attempt, 0.93)
    if is_connect:
        return min(0.90 + 0.005 * attempt, 0.95)
    return min(0.93 + 0.005 * attempt, 0.97)


def generate_data():
    X, y_step, y_topp = [], [], []

    error_types = [
        (True, False, False, False),
        (False, True, False, False),
        (False, False, True, False),
        (False, False, False, True),
    ]

    for is_rep, is_to, is_co, is_ot in error_types:
        for attempt in range(1, MAX_RETRIES + 1):
            for base_temp in [0.0, 0.1, 0.2, 0.3]:
                feats = extract_features(is_rep, is_to, is_co, is_ot, attempt, base_temp)
                X.append(feats)
                y_step.append(expert_step(is_rep, is_to, is_co, is_ot))
                y_topp.append(expert_topp(is_rep, is_to, is_co, is_ot, attempt))

    for _ in range(200):
        etype = RNG.choice(len(error_types))
        is_rep, is_to, is_co, is_ot = error_types[etype]
        attempt = int(RNG.integers(1, MAX_RETRIES + 1))
        base_temp = float(RNG.choice([0.0, 0.1, 0.2, 0.3]))
        feats = extract_features(is_rep, is_to, is_co, is_ot, attempt, base_temp)
        X.append(feats)
        y_step.append(expert_step(is_rep, is_to, is_co, is_ot))
        y_topp.append(expert_topp(is_rep, is_to, is_co, is_ot, attempt))

    return np.array(X), np.array(y_step), np.array(y_topp)


def train_linear_regression(X, y):
    X_b = np.c_[np.ones((len(X), 1)), X]
    w, *_ = np.linalg.lstsq(X_b, y, rcond=None)
    return w


def main():
    X, y_step, y_topp = generate_data()
    print(f"训练样本数: {len(X)}")

    w_step = train_linear_regression(X, y_step)
    w_topp = train_linear_regression(X, y_topp)

    y_step_pred = np.c_[np.ones((len(X), 1)), X] @ w_step
    y_topp_pred = np.c_[np.ones((len(X), 1)), X] @ w_topp
    mae_step = np.mean(np.abs(y_step_pred - y_step))
    mae_topp = np.mean(np.abs(y_topp_pred - y_topp))
    print(f"步长 MAE: {mae_step:.4f}")
    print(f"topP  MAE: {mae_topp:.4f}")

    print("\n关键用例验证:")
    test_cases = [
        (True, False, False, False, 1, 0.0, "重复token a=1"),
        (True, False, False, False, 3, 0.0, "重复token a=3"),
        (True, False, False, False, 6, 0.0, "重复token a=6"),
        (False, True, False, False, 1, 0.0, "超时 a=1"),
        (False, True, False, False, 3, 0.0, "超时 a=3"),
        (False, True, False, False, 6, 0.0, "超时 a=6"),
        (False, False, True, False, 2, 0.0, "连接错误 a=2"),
        (False, False, False, True, 4, 0.2, "其他错误 a=4 base=0.2"),
        (True, False, False, False, 2, 0.2, "重复token base=0.2 a=2"),
    ]
    passed = 0
    for is_rep, is_to, is_co, is_ot, attempt, bt, desc in test_cases:
        feats = extract_features(is_rep, is_to, is_co, is_ot, attempt, bt)
        feats_b = [1.0] + feats
        pred_step = max(0.05, min(0.5, sum(w * f for w, f in zip(w_step, feats_b))))
        pred_topp = max(0.85, min(0.98, sum(w * f for w, f in zip(w_topp, feats_b))))
        exp_step = expert_step(is_rep, is_to, is_co, is_ot)
        exp_topp = expert_topp(is_rep, is_to, is_co, is_ot, attempt)
        step_ok = abs(pred_step - exp_step) < 0.02
        topp_ok = abs(pred_topp - exp_topp) < 0.01
        status = "✓" if (step_ok and topp_ok) else "✗"
        if step_ok and topp_ok:
            passed += 1
        print(f"  {status} {desc}: step={pred_step:.3f}(exp={exp_step:.3f}) topp={pred_topp:.3f}(exp={exp_topp:.3f})")
    print(f"\n关键用例: {passed}/{len(test_cases)}")

    model = {
        "weights_step": list(w_step[1:]),
        "bias_step": float(w_step[0]),
        "weights_topp": list(w_topp[1:]),
        "bias_topp": float(w_topp[0]),
        "features": [
            "is_repeat", "is_timeout", "is_connect", "is_other", "attempt_norm", "base_temp_norm"
        ],
        "mae_step": float(mae_step),
        "mae_topp": float(mae_topp),
    }

    out_path = os.path.join(os.path.dirname(__file__), "vllm_retry_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")


if __name__ == "__main__":
    main()