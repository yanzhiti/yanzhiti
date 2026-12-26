"""同传 LLM 崩溃预测决策树。

解决 simul-audio-worker.py 的真实问题：当前用硬阈值判断何时重载 LLM 防 Vulkan 崩溃：
  - translate 消息: clear_kv_count > 10 → reload
  - session_start 消息: clear_kv_count > 8 → reload
  - reload_llm: ctx_reload_count % 3 == 0 → 全量重载，否则 ctx 重置

记忆里的经验痛点（experience_simul_*.md）：
  - 纯 count 阈值不够：长音频 + 交替方向仍崩
  - threshold=10 太高会漏崩，8 较安全
  - context-only 单独不够（100次仍2崩），需混合：平时 ctx 每5次全量
  - translate_audio 阈值 13，session_start 阈值 8

决策树能学习特征交互（count × 音频长度 × 方向交替 × 消息类型），
推理极快（几次比较 <1μs），可导出为 if-else 或 JSON 树零依赖嵌入 worker。

特征（6个，运行时均可获取）：
  1. clear_kv_count      当前累计 clear_kv 调用数
  2. ctx_reload_count    历史重载次数
  3. audio_length_sec    本次音频长度（秒）
  4. direction_alternating  方向是否与上次不同（0/1）
  5. msg_type            0=session_start, 1=translate
  6. same_dir_streak     连续同方向调用次数

标签：0=不重载, 1=ctx 重载(快~0.6s), 2=全量重载(慢~50s)
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
from sklearn.tree import DecisionTreeClassifier, export_text

RNG = np.random.default_rng(42)
FEATURE_NAMES = [
    "clear_kv_count",
    "ctx_reload_count",
    "audio_length_sec",
    "direction_alternating",
    "msg_type",
    "same_dir_streak",
]


@dataclass
class Rule:
    clear_kv_count: int
    ctx_reload_count: int
    audio_length_sec: float
    direction_alternating: int
    msg_type: int
    same_dir_streak: int

    def label(self) -> int:
        ckv = self.clear_kv_count
        audio = self.audio_length_sec
        alt = self.direction_alternating
        msg = self.msg_type
        streak = self.same_dir_streak
        reload_count = self.ctx_reload_count

        base_threshold = 8 if msg == 0 else 10
        if audio > 10 and alt == 1:
            base_threshold -= 3
        elif audio > 5 and alt == 1:
            base_threshold -= 2
        elif audio > 10 and streak <= 2:
            base_threshold -= 1

        if streak >= 15:
            base_threshold += 2

        if ckv < base_threshold:
            return 0

        if reload_count % 3 == 0:
            return 2
        if ckv >= base_threshold + 4 or (audio > 10 and alt == 1 and ckv >= base_threshold + 2):
            return 2
        return 1


def gen_sample() -> tuple[np.ndarray, int]:
    ckv = int(RNG.integers(0, 20))
    reload_count = int(RNG.integers(0, 12))
    audio = float(RNG.uniform(0.3, 30.0))
    alt = int(RNG.integers(0, 2))
    msg = int(RNG.integers(0, 2))
    streak = int(RNG.integers(0, 20))
    r = Rule(ckv, reload_count, audio, alt, msg, streak)
    x = np.array([ckv, reload_count, audio, alt, msg, streak], dtype=np.float32)
    return x, r.label()


def gen_boundary_samples() -> list[tuple[np.ndarray, int]]:
    samples = []
    for msg in (0, 1):
        for alt in (0, 1):
            for audio in (1.0, 5.0, 8.0, 12.0, 20.0, 30.0):
                for ckv in range(0, 16):
                    for reload_count in range(0, 9):
                        streak = int(RNG.integers(0, 20))
                        r = Rule(ckv, reload_count, audio, alt, msg, streak)
                        x = np.array([ckv, reload_count, audio, alt, msg, streak], dtype=np.float32)
                        samples.append((x, r.label()))
    return samples


def tree_to_json(node, feature_names: list[str]) -> dict:
    """sklearn 树节点转 JSON 决策树（worker 端通用 predict 零依赖）。"""
    if node["leaf"]:
        return {"leaf": True, "label": int(node["class"])}
    return {
        "leaf": False,
        "feature": feature_names[node["feature"]],
        "threshold": float(node["threshold"]),
        "left": tree_to_json(node["left"], feature_names),
        "right": tree_to_json(node["right"], feature_names),
    }


def sklearn_tree_to_json(tree: DecisionTreeClassifier, feature_names: list[str]) -> dict:
    """把 sklearn 决策树转成嵌套 JSON。left = feature <= threshold。"""
    t = tree.tree_
    node_count = t.node_count

    def build(i: int) -> dict:
        if t.children_left[i] == -1:
            cls = int(np.argmax(t.value[i]))
            return {"leaf": True, "label": cls}
        feat = int(t.feature[i])
        thr = float(t.threshold[i])
        return {
            "leaf": False,
            "feature": feature_names[feat],
            "threshold": thr,
            "left": build(int(t.children_left[i])),
            "right": build(int(t.children_right[i])),
        }

    return build(0)


def predict_json_tree(tree: dict, features: dict[str, float]) -> int:
    """JSON 决策树推理（worker 端嵌入此函数即可用）。"""
    node = tree
    while not node["leaf"]:
        v = features[node["feature"]]
        node = node["left"] if v <= node["threshold"] else node["right"]
    return node["label"]


LABEL_NAMES = ["不重载", "ctx 重载", "全量重载"]


def main() -> None:
    print("=== 同传 LLM 崩溃预测决策树 ===")
    print("生成训练数据...")
    samples = [gen_sample() for _ in range(4000)]
    samples.extend(gen_boundary_samples())
    X = np.stack([s[0] for s in samples])
    y = np.array([s[1] for s in samples])
    print(f"  样本数: {len(samples)} (不重载={np.sum(y==0)}, ctx={np.sum(y==1)}, full={np.sum(y==2)})")

    n = len(samples)
    perm = RNG.permutation(n)
    split = int(n * 0.85)
    train_idx, test_idx = perm[:split], perm[split:]
    X_train, y_train = X[train_idx], y[train_idx]
    X_test, y_test = X[test_idx], y[test_idx]
    print(f"训练集: {len(train_idx)}, 测试集: {len(test_idx)}")

    print("\n--- 基线: 当前硬阈值策略 ---")
    baseline_pred = []
    for x in X_test:
        ckv, reload_count, audio, alt, msg, streak = x
        thr = 8 if msg == 0 else 10
        if ckv > thr:
            pred = 2 if reload_count % 3 == 0 else 1
        else:
            pred = 0
        baseline_pred.append(pred)
    baseline_pred = np.array(baseline_pred)
    baseline_acc = float(np.mean(baseline_pred == y_test))
    print(f"基线准确率: {baseline_acc:.4f}")

    print("\n--- 训练决策树 ---")
    model = DecisionTreeClassifier(max_depth=5, min_samples_leaf=20, random_state=42)
    model.fit(X_train, y_train)
    train_acc = model.score(X_train, y_train)
    test_acc = model.score(X_test, y_test)
    print(f"训练准确率: {train_acc:.4f}")
    print(f"测试准确率: {test_acc:.4f}")
    y_pred = model.predict(X_test)
    from sklearn.metrics import classification_report, confusion_matrix
    print(classification_report(y_test, y_pred, target_names=LABEL_NAMES, zero_division=0))
    print("混淆矩阵 (行=真实, 列=预测):")
    print(confusion_matrix(y_test, y_pred))

    print("\n--- 决策树结构 ---")
    print(export_text(model, feature_names=FEATURE_NAMES, max_depth=5))

    json_tree = sklearn_tree_to_json(model, FEATURE_NAMES)
    n_nodes = model.tree_.node_count
    n_leaves = model.tree_.n_leaves
    print(f"\n树节点数: {n_nodes} (叶子 {n_leaves}), 深度: {model.get_depth()}")

    print("\n--- JSON 树推理验证 ---")
    mismatches = 0
    for i in range(min(200, len(X_test))):
        feats = {FEATURE_NAMES[j]: float(X_test[i, j]) for j in range(6)}
        json_pred = predict_json_tree(json_tree, feats)
        sk_pred = int(model.predict([X_test[i]])[0])
        if json_pred != sk_pred:
            mismatches += 1
    print(f"JSON 树 vs sklearn 预测不一致: {mismatches}/200")

    export = {
        "model_type": "decision_tree",
        "feature_names": FEATURE_NAMES,
        "label_names": LABEL_NAMES,
        "tree": json_tree,
        "metrics": {
            "train_accuracy": train_acc,
            "test_accuracy": test_acc,
            "baseline_hardcoded_accuracy": baseline_acc,
            "n_train": len(train_idx),
            "n_test": len(test_idx),
            "n_nodes": int(n_nodes),
            "n_leaves": int(n_leaves),
            "depth": int(model.get_depth()),
        },
        "description": "同传 LLM 崩溃预测: 0=不重载, 1=ctx重载(~0.6s), 2=全量重载(~50s)",
    }
    out_path = "crash_model.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(export, f, indent=2, ensure_ascii=False)
    print(f"\n模型已导出: {out_path}")
    print(f"提升: {(test_acc - baseline_acc) * 100:.2f} 个百分点 (基线 {baseline_acc:.4f} → 决策树 {test_acc:.4f})")


if __name__ == "__main__":
    main()