"""崩溃预测决策树的 Python 端推理与测试。

验证导出的 crash_model.json JSON 树能正确推理，
确保 simul-audio-worker.py 嵌入同一份树得到一致决策。
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
LABEL_NAMES = ["不重载", "ctx 重载", "全量重载"]


def load_model(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def predict_tree(tree: dict, features: dict[str, float]) -> int:
    """JSON 决策树推理：left = feature <= threshold。"""
    node = tree
    while not node["leaf"]:
        v = features[node["feature"]]
        node = node["left"] if v <= node["threshold"] else node["right"]
    return node["label"]


def make_features(
    clear_kv_count: int = 0,
    ctx_reload_count: int = 0,
    audio_length_sec: float = 1.0,
    direction_alternating: int = 0,
    msg_type: int = 0,
    same_dir_streak: int = 0,
) -> dict[str, float]:
    return {
        "clear_kv_count": float(clear_kv_count),
        "ctx_reload_count": float(ctx_reload_count),
        "audio_length_sec": float(audio_length_sec),
        "direction_alternating": float(direction_alternating),
        "msg_type": float(msg_type),
        "same_dir_streak": float(same_dir_streak),
    }


def test_model_loads() -> None:
    m = load_model(HERE / "crash_model.json")
    assert m["model_type"] == "decision_tree"
    assert len(m["feature_names"]) == 6
    assert m["tree"]["leaf"] is False


def test_low_count_no_reload() -> None:
    """clear_kv_count 很低时不应重载。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    for ckv in range(0, 6):
        for msg in (0, 1):
            f = make_features(clear_kv_count=ckv, msg_type=msg)
            assert predict_tree(tree, f) == 0, f"ckv={ckv} msg={msg} 不应重载"


def test_high_count_triggers_reload() -> None:
    """clear_kv_count 很高时应触发重载（1 或 2）。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    for ckv in (14, 16, 18):
        for msg in (0, 1):
            f = make_features(clear_kv_count=ckv, msg_type=msg)
            assert predict_tree(tree, f) in (1, 2), f"ckv={ckv} msg={msg} 应重载"


def test_long_audio_alternating_earlier_reload() -> None:
    """长音频 + 方向交替应比短音频更早触发重载。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    f_short = make_features(clear_kv_count=9, audio_length_sec=2.0, direction_alternating=0, msg_type=1)
    f_long_alt = make_features(clear_kv_count=9, audio_length_sec=15.0, direction_alternating=1, msg_type=1)
    short_pred = predict_tree(tree, f_short)
    long_pred = predict_tree(tree, f_long_alt)
    assert long_pred >= short_pred, "长音频+交替应至少与短音频同等级重载"
    assert long_pred in (1, 2), "长音频+交替+ckv=9 应触发重载"


def test_full_reload_on_high_count() -> None:
    """clear_kv_count 极高应触发全量重载(2)。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    f = make_features(clear_kv_count=16, ctx_reload_count=0, msg_type=1)
    assert predict_tree(tree, f) == 2


def test_predict_is_valid_label() -> None:
    """所有边界组合预测值应在 {0,1,2}。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    for ckv in range(0, 20):
        for reload_c in range(0, 10):
            for audio in (0.5, 5.0, 12.0, 30.0):
                for alt in (0, 1):
                    for msg in (0, 1):
                        f = make_features(
                            clear_kv_count=ckv,
                            ctx_reload_count=reload_c,
                            audio_length_sec=audio,
                            direction_alternating=alt,
                            msg_type=msg,
                        )
                        assert predict_tree(tree, f) in (0, 1, 2)


def test_consistent_with_training_rules() -> None:
    """验证几个关键场景与训练规则一致。"""
    tree = load_model(HERE / "crash_model.json")["tree"]
    f = make_features(clear_kv_count=3, msg_type=0)
    assert predict_tree(tree, f) == 0, "低 count 不重载"
    f = make_features(clear_kv_count=12, msg_type=1, ctx_reload_count=1)
    assert predict_tree(tree, f) in (1, 2), "高 count 应重载"
    f = make_features(clear_kv_count=10, audio_length_sec=20.0, direction_alternating=1, msg_type=1)
    assert predict_tree(tree, f) in (1, 2), "长音频+交替+中 count 应重载"