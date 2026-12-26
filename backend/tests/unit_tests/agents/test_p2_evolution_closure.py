# -*- coding: utf-8 -*-
"""蓝图 P2 闭环：G/H 认知偏好 → 演化反思快照 → 序列化回流。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.evolution_reflection import reflect, ReflectionSnapshot  # noqa: E402
from yanzhiti.agents.experience.schema import ExperienceRecord, TaskOutcome  # noqa: E402
from yanzhiti.agents.sparse_routing import RouteDecision  # noqa: E402
from yanzhiti.agents.active_inference import InferenceResult  # noqa: E402


def _make_record():
    rec = ExperienceRecord(
        task_signature="sig_x",
        intent_summary="t",
        task_type="coding",
        user_query="写代码",
        outcome=TaskOutcome.SUCCESS,
        uses=1,
    )
    return rec


def test_reflect_without_prefs_has_empty_dict():
    snap = reflect(record=_make_record(), activated_principles=["p1"])
    assert snap.cognitive_preferences == {}
    assert "cognitive_preferences" in snap.to_dict()


def test_reflect_with_cognitive_prefs_roundtrip():
    dec = RouteDecision(activated=["coding", "analysis"], scores={"coding": 0.9},
                        hint="x", reason="r")
    res = InferenceResult(predicted_cluster="coding", prediction_error=0.2,
                          confirm=True, prefetch_hint="h")
    prefs = {
        "sparse_activated": dec.activated,
        "user_model_prior": {"coding": 0.8, "analysis": 0.2},
        "prediction_error": res.prediction_error,
        "predicted_cluster": res.predicted_cluster,
    }
    snap = reflect(record=_make_record(), activated_principles=["p1"],
                   cognitive_prefs=prefs)
    d = snap.to_dict()
    assert d["cognitive_preferences"] == prefs
    # 关键回流字段齐备
    assert d["cognitive_preferences"]["sparse_activated"] == ["coding", "analysis"]
    assert d["cognitive_preferences"]["user_model_prior"]["coding"] == 0.8
    assert d["cognitive_preferences"]["prediction_error"] == 0.2


if __name__ == "__main__":
    test_reflect_without_prefs_has_empty_dict()
    test_reflect_with_cognitive_prefs_roundtrip()
    print("ALL P2 EVOLUTION CLOSURE TESTS PASSED")
