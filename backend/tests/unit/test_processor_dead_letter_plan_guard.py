# -*- coding: utf-8 -*-
"""Regression: the dead-letter replay planner must not pollute plain payloads.

2027-01-01 bug: ``_plan_dead_letter_replay`` had no empty-input guard (unlike
``_plan_replay_admission`` / ``_plan_batch_quarantine``), so every payload —
even ``{"a": 1}`` — came back with an extra ``replay_dead_letter_plan`` key
holding an empty plan. That broke the "return the payload unchanged" contract
(``tests/unit/auto_evolve/test_feature_foundry_p1d.py::test_real_product_call_paths_smoke``).
"""

from __future__ import annotations

from core.processor import Processor


def test_plain_payload_is_returned_unchanged():
    proc = Processor()
    assert proc({"a": 1}) == {"a": 1}
    assert proc.last_dead_letter_plan is None


def test_dead_letter_inputs_still_produce_a_plan():
    proc = Processor()
    result = proc(
        {
            "admissions": [
                {"record_id": "r1", "status": "rejected", "reason": "permanent"}
            ],
        }
    )
    plan = result.get("replay_dead_letter_plan")
    assert isinstance(plan, dict), "有死信输入时必须仍然产出计划"
    assert plan.get("dead_letter"), plan
