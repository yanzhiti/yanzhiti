"""
模型16：进化健康等级分类（softmax，13特征→4类）

用小数据集 + 类别权重快速训练。
"""
import json
import math
import random
import os
from collections import Counter

random.seed(42)

def extract_features(trend, strategy, skill, charter):
    t, s, k, c = trend/100.0, strategy/100.0, skill/100.0, charter/100.0
    scores = [trend, strategy, skill, charter]
    norm_scores = [t, s, k, c]
    mean_s = sum(norm_scores) / 4
    count_below_15 = sum(1 for x in scores if x < 15)
    count_below_20 = sum(1 for x in scores if x < 20)
    count_below_45 = sum(1 for x in scores if x < 45)
    count_above_65 = sum(1 for x in scores if x >= 65)
    is_double_low_ts = 1.0 if (trend < 30 and strategy < 30) else 0.0
    is_double_low_kc = 1.0 if (skill < 30 and charter < 30) else 0.0
    return [
        mean_s, min(norm_scores), max(norm_scores),
        count_below_15 / 4.0, count_below_20 / 4.0, count_below_45 / 4.0,
        count_above_65 / 4.0,
        is_double_low_ts, is_double_low_kc,
        t * s, k * c,
        1.0 if min(scores) >= 70 else 0.0, 1.0 if min(scores) >= 60 else 0.0,
    ]

def expert_level(trend, strategy, skill, charter):
    scores = [trend, strategy, skill, charter]
    min_s = min(scores)
    mean_s = sum(scores) / 4
    low_count = sum(1 for s in scores if s < 20)
    if min_s >= 70: return "healthy"
    if mean_s < 20 or low_count >= 2: return "critical"
    if min_s < 15: return "critical"
    if min_s < 45:
        high_count = sum(1 for s in scores if s >= 65)
        if high_count >= 3: return "degraded"
        return "stagnant"
    if min_s < 70:
        if min_s >= 60: return "healthy"
        return "degraded"
    return "healthy"

def generate_data():
    data, labels = [], []
    # 粗网格
    for t in range(0, 101, 10):
        for s in range(0, 101, 10):
            for k in range(0, 101, 10):
                for c in range(0, 101, 10):
                    data.append(extract_features(t, s, k, c))
                    labels.append(expert_level(t, s, k, c))
    # 随机
    for _ in range(2000):
        t, s, k, c = [random.uniform(0, 100) for _ in range(4)]
        data.append(extract_features(t, s, k, c))
        labels.append(expert_level(t, s, k, c))
    # 边界增强：单一极低
    for _ in range(1000):
        for pos in range(4):
            vals = [random.uniform(70, 95) for _ in range(4)]
            vals[pos] = random.uniform(0, 14)
            data.append(extract_features(*vals))
            labels.append(expert_level(*vals))
    # 边界增强：单一低
    for _ in range(1000):
        for pos in range(4):
            vals = [random.uniform(70, 95) for _ in range(4)]
            vals[pos] = random.uniform(15, 44)
            data.append(extract_features(*vals))
            labels.append(expert_level(*vals))
    # 边界增强：双低
    for _ in range(500):
        vals = [random.uniform(0, 25), random.uniform(0, 25),
                random.uniform(60, 95), random.uniform(60, 95)]
        random.shuffle(vals)
        data.append(extract_features(*vals))
        labels.append(expert_level(*vals))
    return data, labels

def softmax(z):
    m = max(z)
    exps = [math.exp(zi - m) for zi in z]
    s = sum(exps)
    return [e / s for e in exps]

def train_softmax(data, labels, num_classes=4, lr=0.2, epochs=300, l2=0.001):
    n = len(data)
    d = len(data[0])
    label_to_idx = {"healthy": 0, "degraded": 1, "stagnant": 2, "critical": 3}
    y = [label_to_idx[l] for l in labels]
    dist = Counter(labels)
    cw = [n / (4.0 * dist[l]) for l in ["healthy", "degraded", "stagnant", "critical"]]
    print(f"  类别权重: {['%.2f'%x for x in cw]}")
    W = [[random.gauss(0, 0.01) for _ in range(d)] for _ in range(num_classes)]
    b = [0.0 for _ in range(num_classes)]
    for epoch in range(epochs):
        gradW = [[0.0]*d for _ in range(num_classes)]
        gradb = [0.0]*num_classes
        loss = 0.0
        for i in range(n):
            z = [sum(W[c][j] * data[i][j] for j in range(d)) + b[c] for c in range(num_classes)]
            p = softmax(z)
            w_i = cw[y[i]]
            for c in range(num_classes):
                err = (p[c] - (1.0 if y[i] == c else 0.0)) * w_i
                for j in range(d): gradW[c][j] += err * data[i][j]
                gradb[c] += err
            loss -= w_i * math.log(p[y[i]] + 1e-12)
        for c in range(num_classes):
            for j in range(d):
                gradW[c][j] = (gradW[c][j] / n) + l2 * W[c][j]
                W[c][j] -= lr * gradW[c][j]
            b[c] -= lr * (gradb[c] / n)
        if (epoch + 1) % 100 == 0:
            print(f"  epoch {epoch+1}/{epochs}  loss={loss/n:.4f}")
    return W, b

def evaluate(data, labels, W, b):
    idx_to_label = {0: "healthy", 1: "degraded", 2: "stagnant", 3: "critical"}
    correct = 0
    for i in range(len(data)):
        z = [sum(W[c][j] * data[i][j] for j in range(len(data[0]))) + b[c] for c in range(4)]
        pred = idx_to_label[z.index(max(z))]
        if pred == labels[i]: correct += 1
    return correct / len(data)

def main():
    print("=== 模型16：进化健康等级分类 ===\n")
    data, labels = generate_data()
    print(f"训练数据: {len(data)} 样本")
    dist = Counter(labels)
    for label in ["healthy", "degraded", "stagnant", "critical"]:
        print(f"  {label}: {dist[label]} ({dist[label]/len(labels)*100:.1f}%)")

    print("\n训练 softmax...")
    W, b = train_softmax(data, labels, lr=0.2, epochs=300, l2=0.001)
    acc = evaluate(data, labels, W, b)
    print(f"\n训练集准确率: {acc*100:.2f}%")

    print("\n关键用例验证:")
    test_cases = [
        (80, 80, 80, 80, "healthy", "全高"), (75, 75, 75, 75, "healthy", "刚好75"),
        (60, 60, 60, 60, "healthy", "全60"), (50, 50, 50, 50, "degraded", "全50"),
        (40, 40, 40, 40, "stagnant", "全低40"), (30, 30, 30, 30, "stagnant", "刚好30"),
        (20, 20, 20, 20, "critical", "极低20"), (0, 0, 0, 0, "critical", "全零"),
        (100, 100, 100, 100, "healthy", "全满"), (20, 20, 80, 80, "critical", "双低"),
        (80, 80, 20, 20, "critical", "双低"), (80, 80, 80, 14, "critical", "单一极低"),
        (80, 80, 80, 44, "degraded", "单一低+3高"),
        (80, 80, 80, 59, "degraded", "单一中"), (80, 80, 80, 69, "healthy", "接近healthy"),
        (44, 80, 80, 80, "degraded", "单一低+3高"),
        (55, 80, 80, 80, "degraded", "单一中"), (65, 65, 65, 65, "healthy", "全65"),
        (10, 90, 90, 90, "critical", "单一极低"), (90, 10, 90, 90, "critical", "策略极低"),
        (80, 80, 80, 30, "stagnant", "单一30+3高"),
        (80, 80, 80, 20, "degraded", "单一20+3高"),
        (50, 50, 80, 80, "degraded", "两中两高"),
        (30, 30, 30, 80, "stagnant", "三低一高"),
    ]
    idx_to_label = {0: "healthy", 1: "degraded", 2: "stagnant", 3: "critical"}
    correct = 0
    for t, s, k, c, expected, desc in test_cases:
        feats = extract_features(t, s, k, c)
        z = [sum(W[ci][j] * feats[j] for j in range(len(feats))) + b[ci] for ci in range(4)]
        pred = idx_to_label[z.index(max(z))]
        ok = "✓" if pred == expected else "✗"
        if pred == expected: correct += 1
        print(f"  {ok} ({t},{s},{k},{c}) → {pred} (期望 {expected})  {desc}")
    print(f"\n关键用例: {correct}/{len(test_cases)} 正确")

    model = {
        "weights": W, "bias": b,
        "features": ["mean_score", "min_score", "max_score", "count_below_15",
                      "count_below_20", "count_below_45", "count_above_65",
                      "double_low_ts", "double_low_kc",
                      "trend_x_strategy", "skill_x_charter", "all_above_70", "all_above_60"],
        "classes": ["healthy", "degraded", "stagnant", "critical"],
        "accuracy": acc,
    }
    out_path = os.path.join(os.path.dirname(__file__), "health_level_model.json")
    with open(out_path, "w") as f:
        json.dump(model, f, indent=2)
    print(f"\n模型已保存: {out_path}")

if __name__ == "__main__":
    main()