"""
KB RRF 融合权重模型 — 逻辑回归（8特征→3类）

替代 knowledge.ts:973 的等权 RRF 融合：
  rrf(chunk) = 1/(K+rank_kw) + 1/(K+rank_vec)
改为动态加权：
  rrf(chunk) = w_kw * 1/(K+rank_kw) + w_vec * 1/(K+rank_vec)

三类输出：
  0 = 偏关键词路 (w_kw=0.7, w_vec=0.3) — 短查询、精确匹配
  1 = 均衡 (w_kw=0.5, w_vec=0.5) — 中等查询
  2 = 偏向量路 (w_kw=0.3, w_vec=0.7) — 长查询、语义匹配

合成数据策略：模拟不同查询特征，用专家规则生成标签。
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


def extract_features(query_length, keyword_hit_count, vector_hit_count, has_vector,
                     overlap_ratio, query_has_chinese, query_word_count, hit_count_diff):
    return [
        min(query_length, 100) / 100.0,
        min(keyword_hit_count, 50) / 50.0,
        min(vector_hit_count, 50) / 50.0,
        1.0 if has_vector else 0.0,
        overlap_ratio,
        1.0 if query_has_chinese else 0.0,
        min(query_word_count, 20) / 20.0,
        hit_count_diff,
    ]


def expert_label(query_length, keyword_hit_count, vector_hit_count, has_vector,
                 overlap_ratio, query_has_chinese, query_word_count, hit_count_diff):
    if not has_vector or vector_hit_count == 0:
        return 0

    score = 0.0

    if query_word_count <= 3:
        score -= 1.5
    elif query_word_count >= 10:
        score += 1.5

    if query_length <= 10:
        score -= 0.8
    elif query_length >= 50:
        score += 0.8

    if keyword_hit_count > vector_hit_count * 1.5:
        score -= 0.6
    elif vector_hit_count > keyword_hit_count * 1.5:
        score += 0.6

    if overlap_ratio > 0.5:
        score *= 0.5

    if query_has_chinese and query_word_count <= 4:
        score -= 0.5

    if hit_count_diff > 0.5:
        if keyword_hit_count > vector_hit_count:
            score -= 0.4
        else:
            score += 0.4

    if score <= -0.8:
        return 0
    elif score >= 0.8:
        return 2
    else:
        return 1


def generate_data(n=2000):
    X, y = [], []
    for _ in range(n):
        query_word_count = random.randint(1, 20)
        query_length = query_word_count * random.randint(2, 8)
        query_has_chinese = random.random() < 0.5

        has_vector = random.random() < 0.8
        keyword_hit_count = random.randint(0, 50)
        vector_hit_count = random.randint(0, 50) if has_vector else 0

        total = keyword_hit_count + vector_hit_count
        if total > 0:
            overlap = random.randint(0, min(keyword_hit_count, vector_hit_count))
            overlap_ratio = overlap / max(keyword_hit_count, vector_hit_count, 1)
        else:
            overlap_ratio = 0.0

        hit_count_diff = abs(keyword_hit_count - vector_hit_count) / max(keyword_hit_count, vector_hit_count, 1)

        label = expert_label(query_length, keyword_hit_count, vector_hit_count, has_vector,
                             overlap_ratio, query_has_chinese, query_word_count, hit_count_diff)

        if random.random() < 0.1:
            if label == 0: label = 1
            elif label == 2: label = 1

        X.append(extract_features(query_length, keyword_hit_count, vector_hit_count, has_vector,
                                  overlap_ratio, query_has_chinese, query_word_count, hit_count_diff))
        y.append(label)

    return np.array(X), np.array(y)


def main():
    X, y = generate_data(2000)
    print(f"样本数: {len(X)}")
    for c in [0, 1, 2]:
        print(f"  类{c}: {sum(y == c)}")

    model = LogisticRegression(max_iter=2000, C=1.0, random_state=42)
    model.fit(X, y)

    train_acc = model.score(X, y)
    print(f"\n训练准确率: {train_acc:.4f}")

    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=42)
    cv_scores = cross_val_score(model, X, y, cv=cv, scoring="accuracy")
    print(f"5折CV准确率: {cv_scores.mean():.4f} ± {cv_scores.std():.4f}")

    feature_names = [
        "query_length_norm", "keyword_hit_norm", "vector_hit_norm", "has_vector",
        "overlap_ratio", "has_chinese", "word_count_norm", "hit_diff",
    ]
    print("\n特征权重 (每类):")
    for c in [0, 1, 2]:
        print(f"  类{c}:")
        for name, coef in zip(feature_names, model.coef_[c]):
            print(f"    {name:25s}: {coef:+.6f}")
        print(f"    {'bias':25s}: {model.intercept_[c]:+.6f}")

    test_cases = [
        ("短查询+关键词多", 5, 40, 10, True, 0.2, True, 2, 0.6, 0),
        ("长查询+向量多", 80, 10, 45, True, 0.2, False, 15, 0.6, 2),
        ("中等查询+均衡", 30, 25, 25, True, 0.4, True, 6, 0.0, 1),
        ("无向量路", 10, 30, 0, False, 0.0, True, 3, 1.0, 0),
        ("中文短查询", 6, 35, 15, True, 0.3, True, 2, 0.4, 0),
        ("英文长查询", 100, 15, 40, True, 0.2, False, 18, 0.5, 2),
        ("高重叠→均衡", 20, 30, 30, True, 0.8, True, 5, 0.0, 1),
        ("关键词远多于向量", 8, 45, 5, True, 0.1, True, 2, 0.8, 0),
        ("向量远多于关键词", 60, 5, 45, True, 0.1, False, 12, 0.8, 2),
    ]

    print("\n关键用例验证:")
    correct = 0
    for name, ql, kh, vh, hv, ovr, hc, wc, hd, expected in test_cases:
        feats = extract_features(ql, kh, vh, hv, ovr, hc, wc, hd)
        pred = model.predict([feats])[0]
        ok = "✓" if pred == expected else "✗"
        if pred == expected:
            correct += 1
        print(f"  {ok} {name:25s}: pred={pred} expected={expected}")
    print(f"\n关键用例: {correct}/{len(test_cases)} 正确")

    weights = {
        "weights": model.coef_.tolist(),
        "intercepts": model.intercept_.tolist(),
        "featureNames": feature_names,
        "nFeatures": 8,
        "nClasses": 3,
        "classes": [0, 1, 2],
        "classWeights": [
            {"kw": 0.7, "vec": 0.3},
            {"kw": 0.5, "vec": 0.5},
            {"kw": 0.3, "vec": 0.7},
        ],
        "trainAccuracy": float(train_acc),
        "cvAccuracy": float(cv_scores.mean()),
        "cvStd": float(cv_scores.std()),
        "nSamples": len(X),
    }

    out_path = Path(__file__).parent / "rrf_weight_model.json"
    out_path.write_text(json.dumps(weights, indent=2), encoding="utf-8")
    print(f"\n模型已保存: {out_path}")


if __name__ == "__main__":
    main()