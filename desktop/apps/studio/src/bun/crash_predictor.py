"""同传 LLM 崩溃预测决策树（零依赖，纯 Python）。

由 scripts/silence-detector/train_crash_predictor.py 训练导出。
替代 simul-audio-worker.py 原硬阈值（clear_kv_count > 10 / > 8 + ctx_reload_count % 3），
考虑特征交互：count × 音频长度 × 方向交替 × 消息类型。

特征：
  clear_kv_count       当前累计 clear_kv 调用数
  ctx_reload_count     历史重载次数
  audio_length_sec     本次音频长度（秒）
  direction_alternating 方向是否与上次不同（0/1）
  msg_type             0=session_start, 1=translate
  same_dir_streak      连续同方向调用次数

返回：0=不重载, 1=ctx 重载(~0.6s), 2=全量重载(~50s)
推理：5 次比较，<1μs
"""

CRASH_TREE = {
    "leaf": False, "feature": "clear_kv_count", "threshold": 8.5,
    "left": {
        "leaf": False, "feature": "clear_kv_count", "threshold": 6.5,
        "left": {
            "leaf": False, "feature": "clear_kv_count", "threshold": 4.5,
            "left": {"leaf": True, "label": 0},
            "right": {
                "leaf": False, "feature": "direction_alternating", "threshold": 0.5,
                "left": {"leaf": True, "label": 0},
                "right": {
                    "leaf": False, "feature": "msg_type", "threshold": 0.5,
                    "left": {"leaf": True, "label": 0},
                    "right": {"leaf": True, "label": 0},
                },
            },
        },
        "right": {
            "leaf": False, "feature": "direction_alternating", "threshold": 0.5,
            "left": {
                "leaf": False, "feature": "msg_type", "threshold": 0.5,
                "left": {
                    "leaf": False, "feature": "clear_kv_count", "threshold": 7.5,
                    "left": {"leaf": True, "label": 0},
                    "right": {"leaf": True, "label": 1},
                },
                "right": {"leaf": True, "label": 0},
            },
            "right": {
                "leaf": False, "feature": "audio_length_sec", "threshold": 10.084024429321289,
                "left": {
                    "leaf": False, "feature": "clear_kv_count", "threshold": 7.5,
                    "left": {"leaf": True, "label": 0},
                    "right": {"leaf": True, "label": 1},
                },
                "right": {
                    "leaf": False, "feature": "msg_type", "threshold": 0.5,
                    "left": {"leaf": True, "label": 2},
                    "right": {"leaf": True, "label": 1},
                },
            },
        },
    },
    "right": {
        "leaf": False, "feature": "clear_kv_count", "threshold": 13.5,
        "left": {
            "leaf": False, "feature": "direction_alternating", "threshold": 0.5,
            "left": {
                "leaf": False, "feature": "clear_kv_count", "threshold": 9.5,
                "left": {
                    "leaf": False, "feature": "msg_type", "threshold": 0.5,
                    "left": {"leaf": True, "label": 1},
                    "right": {"leaf": True, "label": 0},
                },
                "right": {
                    "leaf": False, "feature": "ctx_reload_count", "threshold": 0.5,
                    "left": {"leaf": True, "label": 2},
                    "right": {"leaf": True, "label": 1},
                },
            },
            "right": {
                "leaf": False, "feature": "audio_length_sec", "threshold": 7.726953029632568,
                "left": {
                    "leaf": False, "feature": "clear_kv_count", "threshold": 9.5,
                    "left": {"leaf": True, "label": 0},
                    "right": {"leaf": True, "label": 1},
                },
                "right": {
                    "leaf": False, "feature": "audio_length_sec", "threshold": 9.914731979370117,
                    "left": {"leaf": True, "label": 2},
                    "right": {"leaf": True, "label": 2},
                },
            },
        },
        "right": {
            "leaf": False, "feature": "same_dir_streak", "threshold": 14.5,
            "left": {"leaf": True, "label": 2},
            "right": {
                "leaf": False, "feature": "clear_kv_count", "threshold": 15.5,
                "left": {
                    "leaf": False, "feature": "msg_type", "threshold": 0.5,
                    "left": {"leaf": True, "label": 2},
                    "right": {"leaf": True, "label": 2},
                },
                "right": {"leaf": True, "label": 2},
            },
        },
    },
}

LABEL_NAMES = ["不重载", "ctx 重载", "全量重载"]


def predict_reload_action(
    clear_kv_count: int,
    ctx_reload_count: int,
    audio_length_sec: float,
    direction_alternating: int,
    msg_type: int,
    same_dir_streak: int,
) -> int:
    """决策树推理。返回 0=不重载, 1=ctx 重载, 2=全量重载。"""
    node = CRASH_TREE
    feats = {
        "clear_kv_count": float(clear_kv_count),
        "ctx_reload_count": float(ctx_reload_count),
        "audio_length_sec": float(audio_length_sec),
        "direction_alternating": float(direction_alternating),
        "msg_type": float(msg_type),
        "same_dir_streak": float(same_dir_streak),
    }
    while not node["leaf"]:
        node = node["left"] if feats[node["feature"]] <= node["threshold"] else node["right"]
    return node["label"]