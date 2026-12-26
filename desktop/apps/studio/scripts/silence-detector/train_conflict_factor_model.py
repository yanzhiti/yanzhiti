"""
模型18：记忆冲突解决因子（线性回归，8特征→2输出）

替代 memory-evolution.ts:82-83 的固定 CONFLICT_OLD_FACTOR=0.5 / CONFLICT_NEW_FACTOR=0.8。

痛点：
- 偏好冲突（"我现在喜欢吃辣"）应几乎完全替换旧记忆（old=0.3, new=0.9）
- 事实冲突（"API 是 v2 不是 v1"）应部分覆盖（old=0.5, new=0.8）
- 经验冲突（"再试一次，还是可行"）应 barely 削弱旧记忆（old=0.7, new=0.7）
- 高权重记忆应更抗冲突（old_factor 更高）

特征：
  1. is_preference  — 偏好类
  2. is_fact        — 事实类
  3. is_experience  — 经验类
  4. is_skill       — 技能类
  5. old_weight_norm — 旧记忆权重/10
  6. time_gap_norm  — 时间差/365天
  7. weight_x_time  — 交互
  8. is_high_weight — 权重 > 5
"""
import json
import math
import random
import os

random.seed(42)

def extract_features(category, old_weight, time_gap_days):
    is_pref = 1.0 if category == "preference" else 0.0
    is_fact = 1.0 if category == "fact" else 0.0
    is_exp = 1.0 if category == "experience" else 0.0
    is_skill = 1.0 if category == "skill" else 0.0
    w_norm = min(old_weight / 10.0, 1.0)
    t_norm = min(time_gap_days / 365.0, 1.0)
    return [is_pref, is_fact, is_exp, is_skill, w_norm, t_norm, w_norm * t_norm, 1.0 if old_weight > 5 else 0.0]

def expert_factors(category, old_weight, time_gap_days):
    """
    专家标注：
    - 基础因子按类别不同
    - 高权重记忆更抗冲突（old_factor 提高）
    - 时间越久远，旧记忆越容易被替换（old_factor 降低）
    """
    base_old = {"preference": 0.3, "fact": 0.5, "experience": 0.7, "skill": 0.4, "other": 0.5}
    base_new = {"preference": 0.9, "fact": 0.8, "experience": 0.7, "skill": 0.85, "other": 0.8}

    old_f = base_old[category]
    new_f = base_new[category]

    # 高权重记忆更抗冲突
    if old_weight > 5:
        old_f += 0.1 * min((old_weight - 5) / 5, 1)
    # 时间越久远，旧记忆越容易被替换
    if time_gap_days > 30:
        old_f -= 0.1 * min((time_gap_days - 30) / 180, 1)

    old_f = max(0.1, min(0.9, old_f))
    new_f = max(0.3, min(0.95, new_f))
    return old_f, new_f

def generate_data():
    data, targets_old, targets_new = [], [], []
    categories = ["preference", "fact", "experience", "skill", "other"]
    for cat in categories:
        for w in [0.5, 1, 2, 3, 5, 7, 10]:
            for t in [0, 1, 7, 30, 90, 180, 365]:
                feats = extract_features(cat, w, t)
                old_f, new_f = expert_factors(cat, w, t)
                data.append(feats)
                targets_old.append(old_f)
                targets_new.append(new_f)
    for _ in range(2000):
        cat = random.choice(categories)
        w = random.uniform(0.1, 15)
        t = random.uniform(0, 500)
        data.append(extract_features(cat, w, t))
        old_f, new_f = expert_factors(cat, w, t)
        targets_old.append(old_f)
        targets_new.append(new_f)
    return data, targets_old, targets_new

def train_regression(data, targets, lr=0.05, epochs=500, l2=0.001):
    n = len(data)
    d = len(data[0])
    w = [0.0] * d
    b = 0.0
    for epoch in range(epochs):
        grad_w = [0.0] * d
        grad_b = 0.0
        loss = 0.0
        for i in range(n):
            pred = sum(w[j] * data[i][j] for j in range(d)) + b
            err = pred - targets[i]
            for j in range(d): grad_w[j] += err * data[i][j]
            grad_b += err
            loss += err * err
        for j in range(d):
            grad_w[j] = (grad_w[j] / n) + l2 * w[j]
            w[j] -= lr * grad_w[j]
        b -= lr * (grad_b / n)
        if (epoch + 1) % 100 == 0:
            print(f"  epoch {epoch+1}/{epochs}  mse={loss/n:.4f}")
    return w, b

def main():
    print("=== 模型18：记忆冲突解决因子 ===\n")
    data, targets_old, targets_new = generate_data()
    print(f"训练数据: {len(data)} 样本")

    print("\n训练 old_factor 回归...")
    w_old, b_old = train_regression(data, targets_old, lr=0.05, epochs=500)
    mae_old = sum(abs(sum(w_old[j]*data[i][j] for j in range(len(w_old)))+b_old - targets_old[i]) for i in range(len(data))) / len(data)
    print(f"old_factor MAE: {mae_old:.4f}")

    print("\n训练 new_factor 回归...")
    w_new, b_new = train_regression(data, targets_new, lr=0.05, epochs=500)
    mae_new = sum(abs(sum(w_new[j]*data[i][j] for j in range(len(w_new)))+b_new - targets_new[i]) for i in range(len(data))) / len(data)
    print(f"new_factor MAE: {mae_new:.4f}")

    print("\n关键用例验证:")
    test_cases = [
        ("preference", 2, 30, "偏好冲突→低old高new"),
        ("fact", 3, 7, "事实冲突→中old高new"),
        ("experience", 2, 90, "经验冲突→高old中new"),
        ("skill", 3, 30, "技能冲突→低old高new"),
        ("other", 2, 30, "其他冲突→默认"),
        ("preference", 8, 30, "高权重偏好→old提高"),
        ("fact", 10, 180, "高权重+久远事实→old平衡"),
        ("experience", 1, 365, "低权重+久远经验→old降低"),
        ("preference", 1, 0, "刚创建偏好冲突→old最低"),
        ("fact", 5, 90, "中权重事实→中等"),
    ]
    correct = 0
    for cat, w, t, desc in test_cases:
        feats = extract_features(cat, w, t)
        pred_old = sum(w_old[j]*feats[j] for j in range(len(w_old))) + b_old
        pred_new = sum(w_new[j]*feats[j] for j in range(len(w_new))) + b_new
        exp_old, exp_new = expert_factors(cat, w, t)
        old_ok = abs(pred_old - exp_old) < 0.1
        new_ok = abs(pred_new - exp_new) < 0.1
        ok = "✓" if old_ok and new_ok else "✗"
        if old_ok and new_ok: correct += 1
        print(f"  {ok} {cat}(w={w},t={t}) → old={pred_old:.2f}/{exp_old:.2f} new={pred_new:.2f}/{exp_new:.2f}  {desc}")
    print(f"\n关键用例: {correct}/{len(test_cases)} 正确")

    model = {
        "weights_old": w_old, "bias_old": b_old,
        "weights_new": w_new, "bias_new": b_new,
        "features": ["is_preference", "is_fact", "is_experience", "is_skill",
                      "old_weight_norm", "time_gap_norm", "weight_x_time", "is_high_weight"],
        "mae_old": mae_old, "mae_new": mae_new,
    }
    out_path = os.path.join(os.path.dirname(__file__), "conflict_factor_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")

if __name__ == "__main__":
    main()