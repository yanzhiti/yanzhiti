# -*- coding: utf-8 -*-
"""P2-H 长期用户模型（跨会话意图先验持久化）端到端验证。"""

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.experience.store import ExperienceStore  # noqa: E402
from yanzhiti.agents.active_inference import (  # noqa: E402
    IntentPrior,
    save_user_model,
    load_user_model,
    USER_MODEL_TYPE,
)


def test_save_and_load_roundtrip():
    store = ExperienceStore(data_dir=tempfile.mkdtemp())
    # 会话 A：累计真实混合意图（coding + analysis 区分清晰）
    pa = IntentPrior(window=6)
    for q in ["写 python 代码", "分析数据报表", "写后端服务", "分析报错原因",
              "写前端页面", "分析性能瓶颈"]:
        pa.observe(q)
    dist_a = pa.distribution()
    assert "coding" in dist_a and "analysis" in dist_a

    assert save_user_model(store, "user_x", pa)

    # 会话 B：冷启动 —— 新进程/新会话，先验为空
    pb = IntentPrior(window=6)
    assert pb.distribution() == {}
    ok = load_user_model(store, "user_x", pb)
    assert ok
    dist_b = pb.distribution()
    # 比例近似恢复（误差来自窗口取整，容忍 ±0.2）
    assert abs(dist_b.get("coding", 0) - dist_a.get("coding", 0)) < 0.25
    assert abs(dist_b.get("analysis", 0) - dist_a.get("analysis", 0)) < 0.25

    # 冷启动后预测应基于恢复的分布工作
    r = pb.predict("写代码")
    assert r.predicted_cluster == "coding"


def test_load_missing_user_returns_false():
    store = ExperienceStore(data_dir=tempfile.mkdtemp())
    p = IntentPrior()
    assert load_user_model(store, "nobody", p) is False
    assert p.distribution() == {}


def test_save_no_prior_is_noop():
    store = ExperienceStore(data_dir=tempfile.mkdtemp())
    p = IntentPrior()
    assert save_user_model(store, "empty", p) is False  # 空先验不写


def test_user_model_type_constant():
    assert USER_MODEL_TYPE == "user_model"


def test_personalization_hint_strong_prior():
    p = IntentPrior(window=6)
    p.from_distribution({"coding": 0.8, "analysis": 0.2})
    hint = p.personalization_hint()
    # window=6 时 coding 0.8→5/6≈83%（取整近似），主导簇占比 >=0.5 触发注入
    assert "代码/工程类任务" in hint and "83%" in hint
    assert "分析/诊断类任务" in hint  # 次簇也出现


def test_personalization_hint_weak_prior_is_empty():
    p = IntentPrior(window=6)
    p.from_distribution({"coding": 0.3, "analysis": 0.3, "writing": 0.4})
    # 主导簇 0.4 < 0.5 阈值 → 不注入
    assert p.personalization_hint() == ""


def test_personalization_hint_empty_prior_is_empty():
    p = IntentPrior(window=6)
    assert p.personalization_hint() == ""


if __name__ == "__main__":
    test_save_and_load_roundtrip()
    test_load_missing_user_returns_false()
    test_save_no_prior_is_noop()
    test_user_model_type_constant()
    test_personalization_hint_strong_prior()
    test_personalization_hint_weak_prior_is_empty()
    test_personalization_hint_empty_prior_is_empty()
    print("ALL P2-H LONG-TERM TESTS PASSED")
