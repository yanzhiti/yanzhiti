"""
模型17：记忆判重分类（逻辑回归，8特征）

替代 memory.ts 的固定阈值 OVERLAP_DUPLICATE_THRESHOLD=0.85 / VECTOR_DUPLICATE_THRESHOLD=0.9。

痛点：
- 短记忆（"我喜欢猫"）和长记忆（详细偏好）的最优阈值不同
- 固定阈值导致：语义相同但用词不同的记忆被重复存储，或细节不同的记忆被误合并

特征：
  1. overlap       — 词元包含度 0-1
  2. vector_sim    — 向量余弦 0-1
  3. avg_length    — 平均词元数/50（归一化）
  4. length_ratio  — 短/长比 0-1
  5. is_short      — 双方都 < 10 词元
  6. is_long       — 双方都 > 30 词元
  7. overlap_x_len — 交互（高重叠+长 → 更可能是重复）
  8. vector_x_len  — 交互（高向量+长 → 更可能是重复）
"""
import json
import math
import random
import os
from collections import Counter

random.seed(42)

def extract_features(overlap, vector_sim, len1, len2):
    avg_len = (len1 + len2) / 2
    ratio = min(len1, len2) / max(len1, len2) if max(len1, len2) > 0 else 0
    is_short = 1.0 if (len1 < 10 and len2 < 10) else 0.0
    is_long = 1.0 if (len1 > 30 and len2 > 30) else 0.0
    avg_norm = min(avg_len / 50.0, 1.0)
    return [
        overlap,
        vector_sim,
        avg_norm,
        ratio,
        is_short,
        is_long,
        overlap * avg_norm,
        vector_sim * avg_norm,
        overlap * is_short,
        overlap * is_long,
        vector_sim * is_short,
        vector_sim * is_long,
    ]

def expert_label(overlap, vector_sim, len1, len2):
    """
    专家标注：
    - overlap > 0.92 → duplicate（几乎完全包含）
    - vector_sim > 0.95 → duplicate（语义几乎相同）
    - 短记忆（<10词元）：阈值更严格（0.90 overlap / 0.93 vector）
    - 长记忆（>30词元）：阈值更宽松（0.80 overlap / 0.85 vector）
    - 中等长度：用原阈值（0.85 / 0.90）
    """
    avg_len = (len1 + len2) / 2
    is_short = avg_len < 10
    is_long = avg_len > 30

    # 自适应阈值
    if is_short:
        overlap_thresh = 0.92
        vector_thresh = 0.93
    elif is_long:
        overlap_thresh = 0.80
        vector_thresh = 0.85
    else:
        overlap_thresh = 0.85
        vector_thresh = 0.90

    if overlap >= overlap_thresh:
        return "duplicate"
    if vector_sim >= vector_thresh:
        return "duplicate"
    # 混合信号：overlap 和 vector_sim 都接近阈值
    if overlap >= overlap_thresh - 0.05 and vector_sim >= vector_thresh - 0.05:
        if avg_len > 20:  # 长记忆容忍更低的单个信号
            return "duplicate"
    return "unique"

def generate_data():
    data, labels = [], []
    # 网格采样
    for ov in range(0, 101, 5):
        for vs in range(0, 101, 5):
            for l1 in [3, 5, 8, 12, 20, 30, 50, 80]:
                for l2 in [3, 5, 8, 12, 20, 30, 50, 80]:
                    data.append(extract_features(ov/100, vs/100, l1, l2))
                    labels.append(expert_label(ov/100, vs/100, l1, l2))
    # 随机采样
    for _ in range(3000):
        ov = random.uniform(0, 1)
        vs = random.uniform(0, 1)
        l1 = random.randint(2, 100)
        l2 = random.randint(2, 100)
        data.append(extract_features(ov, vs, l1, l2))
        labels.append(expert_label(ov, vs, l1, l2))
    # 边界用例
    boundary_cases = [
        (0.95, 0.95, 5, 5, "duplicate", "短+高重叠"),
        (0.88, 0.90, 5, 5, "unique", "短+中重叠→unique"),
        (0.85, 0.88, 20, 20, "duplicate", "中+原阈值"),
        (0.84, 0.89, 20, 20, "unique", "中+刚好低于阈值"),
        (0.82, 0.86, 50, 50, "duplicate", "长+宽松阈值"),
        (0.79, 0.84, 50, 50, "unique", "长+刚好低于宽松阈值"),
        (0.50, 0.50, 10, 10, "unique", "低重叠"),
        (1.0, 1.0, 10, 10, "duplicate", "完全相同"),
        (0.92, 0.85, 8, 8, "duplicate", "短+高overlap低vector"),
        (0.85, 0.93, 8, 8, "duplicate", "短+低overlap高vector"),
        (0.80, 0.80, 50, 50, "duplicate", "长+刚好到阈值"),
        (0.79, 0.79, 50, 50, "unique", "长+刚好低于阈值"),
        (0.83, 0.83, 35, 35, "duplicate", "长+中等信号"),
        (0.82, 0.82, 35, 35, "unique", "长+中等信号刚好低"),
        (0.90, 0.90, 3, 3, "unique", "极短+中高信号但阈值严格"),
        (0.93, 0.93, 3, 3, "duplicate", "极短+高信号"),
    ]
    for ov, vs, l1, l2, expected, desc in boundary_cases:
        data.append(extract_features(ov, vs, l1, l2))
        labels.append(expert_label(ov, vs, l1, l2))
    return data, labels

def sigmoid(z):
    return 1.0 / (1.0 + math.exp(-z))

def train_logistic(data, labels, lr=0.1, epochs=500, l2=0.001):
    n = len(data)
    d = len(data[0])
    y = [1.0 if l == "duplicate" else 0.0 for l in labels]
    w = [0.0] * d
    b = 0.0
    for epoch in range(epochs):
        grad_w = [0.0] * d
        grad_b = 0.0
        loss = 0.0
        for i in range(n):
            z = sum(w[j] * data[i][j] for j in range(d)) + b
            p = sigmoid(z)
            err = p - y[i]
            for j in range(d): grad_w[j] += err * data[i][j]
            grad_b += err
            loss -= y[i] * math.log(p + 1e-12) + (1 - y[i]) * math.log(1 - p + 1e-12)
        for j in range(d):
            grad_w[j] = (grad_w[j] / n) + l2 * w[j]
            w[j] -= lr * grad_w[j]
        b -= lr * (grad_b / n)
        if (epoch + 1) % 100 == 0:
            print(f"  epoch {epoch+1}/{epochs}  loss={loss/n:.4f}")
    return w, b

def evaluate(data, labels, w, b):
    correct = 0
    for i in range(len(data)):
        z = sum(w[j] * data[i][j] for j in range(len(w))) + b
        pred = "duplicate" if sigmoid(z) > 0.5 else "unique"
        if pred == labels[i]: correct += 1
    return correct / len(data)

def kfold_cv(data, labels, k=5):
    n = len(data)
    indices = list(range(n))
    random.shuffle(indices)
    fold_size = n // k
    accs = []
    for fold in range(k):
        start = fold * fold_size
        end = start + fold_size if fold < k - 1 else n
        val_idx = set(indices[start:end])
        tr_d = [data[i] for i in range(n) if i not in val_idx]
        tr_l = [labels[i] for i in range(n) if i not in val_idx]
        va_d = [data[i] for i in range(n) if i in val_idx]
        va_l = [labels[i] for i in range(n) if i in val_idx]
        w, b = train_logistic(tr_d, tr_l, epochs=300)
        acc = evaluate(va_d, va_l, w, b)
        accs.append(acc)
        print(f"  fold {fold+1}: acc={acc:.4f}")
    return sum(accs) / len(accs)

def main():
    print("=== 模型17：记忆判重分类 ===\n")
    data, labels = generate_data()
    print(f"训练数据: {len(data)} 样本")
    dist = Counter(labels)
    for label in ["duplicate", "unique"]:
        print(f"  {label}: {dist[label]} ({dist[label]/len(labels)*100:.1f}%)")

    print("\n训练逻辑回归...")
    w, b = train_logistic(data, labels, lr=0.1, epochs=500, l2=0.001)
    acc = evaluate(data, labels, w, b)
    print(f"\n训练集准确率: {acc*100:.2f}%")

    print("\n5折交叉验证...")
    cv_acc = kfold_cv(data, labels, k=5)
    print(f"CV 准确率: {cv_acc*100:.2f}%")

    print("\n关键用例验证:")
    test_cases = [
        (0.95, 0.95, 5, 5, "duplicate", "短+高重叠"),
        (0.88, 0.90, 5, 5, "unique", "短+中重叠→unique"),
        (0.85, 0.88, 20, 20, "duplicate", "中+原阈值"),
        (0.84, 0.89, 20, 20, "unique", "中+刚好低于阈值"),
        (0.82, 0.86, 50, 50, "duplicate", "长+宽松阈值"),
        (0.79, 0.84, 50, 50, "unique", "长+刚好低于宽松阈值"),
        (0.50, 0.50, 10, 10, "unique", "低重叠"),
        (1.0, 1.0, 10, 10, "duplicate", "完全相同"),
        (0.92, 0.85, 8, 8, "duplicate", "短+高overlap低vector"),
        (0.85, 0.93, 8, 8, "duplicate", "短+低overlap高vector"),
        (0.80, 0.80, 50, 50, "duplicate", "长+刚好到阈值"),
        (0.79, 0.79, 50, 50, "unique", "长+刚好低于阈值"),
        (0.93, 0.93, 3, 3, "duplicate", "极短+高信号"),
        (0.90, 0.90, 3, 3, "unique", "极短+中高信号但阈值严格"),
    ]
    correct = 0
    for ov, vs, l1, l2, expected, desc in test_cases:
        feats = extract_features(ov, vs, l1, l2)
        z = sum(w[j] * feats[j] for j in range(len(w))) + b
        pred = "duplicate" if sigmoid(z) > 0.5 else "unique"
        prob = sigmoid(z)
        ok = "✓" if pred == expected else "✗"
        if pred == expected: correct += 1
        print(f"  {ok} ov={ov:.2f} vs={vs:.2f} len=({l1},{l2}) → {pred}({prob:.2f}) (期望 {expected})  {desc}")
    print(f"\n关键用例: {correct}/{len(test_cases)} 正确")

    model = {
        "weights": w, "bias": b,
        "features": ["overlap", "vector_sim", "avg_length", "length_ratio",
                      "is_short", "is_long", "overlap_x_len", "vector_x_len",
                      "overlap_x_short", "overlap_x_long", "vector_x_short", "vector_x_long"],
        "accuracy": acc, "cv_accuracy": cv_acc,
    }
    out_path = os.path.join(os.path.dirname(__file__), "memory_dedup_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")

if __name__ == "__main__":
    main()