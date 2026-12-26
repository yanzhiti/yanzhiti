# -*- coding: utf-8 -*-
"""Wiring tests for processor_payload_anomaly_explainer in core/processor.py."""

from auto_evolve.engine import feature_registry
from core.processor import Processor


def test_explainer_called_after_guard_and_records_explanation(monkeypatch):
    real_call = feature_registry.call
    seen = []

    def wrapped(name, *args, **kwargs):
        if name == "processor_payload_anomaly_explainer":
            seen.append(args)
            return {
                "decision": "allow",
                "processable": True,
                "replay_required": False,
                "must_reject": False,
                "fields": [],
                "reasons": [],
            }
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    payload = {"id": "A1", "amount": 12.5, "meta": {"ok": True}}
    result = proc(payload)
    assert result["id"] == "A1"
    assert isinstance(proc.last_anomaly_report, dict)
    assert proc.last_anomaly_report["decision"] == "allow"
    assert len(seen) == 1
    # args: payload, contract_report, repair_plan
    assert seen[0][0] == payload
    assert isinstance(seen[0][1], dict)
    assert seen[0][2] is None


def test_explainer_receives_repair_plan_when_payload_repaired(monkeypatch):
    real_call = feature_registry.call
    seen_plans = []

    def wrapped(name, *args, **kwargs):
        if name == "processor_payload_contract_guard":
            return {
                "ok": False,
                "violations": [{
                    "path": "age",
                    "kind": "type_mismatch",
                    "detail": "expected int, got str",
                }],
                "suggestions": [],
                "checked_fields": 2,
            }
        if name == "processor_payload_anomaly_explainer":
            seen_plans.append(args[2])
            return {
                "decision": "replay",
                "processable": False,
                "replay_required": True,
                "must_reject": False,
                "fields": [],
                "reasons": ["repairable_contract_violation"],
            }
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    proc({"age": "42", "score": 1.5})
    assert isinstance(proc.last_repair_plan, dict)
    assert seen_plans and seen_plans[0] == proc.last_repair_plan
    assert proc.last_anomaly_report["decision"] == "replay"


def test_explainer_exception_is_isolated(monkeypatch):
    real_call = feature_registry.call

    def wrapped(name, *args, **kwargs):
        if name == "processor_payload_anomaly_explainer":
            raise RuntimeError("explainer down")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    result = proc({"id": "A1", "amount": 1.0, "meta": {}})
    assert result["id"] == "A1"
    assert proc.last_anomaly_report is None


def test_env_disable_skips_explainer(monkeypatch):
    monkeypatch.setenv("YZT_PAYLOAD_ANOMALY_EXPLAINER", "0")
    proc = Processor()
    result = proc({"id": "A1", "amount": 1.0, "meta": {}})
    assert result["id"] == "A1"
    assert proc.last_anomaly_report is None


def test_real_registry_end_to_end_allow_and_reject():
    proc = Processor()
    out = proc({"id": "A1", "amount": 12.5, "meta": {"ok": True}})
    assert out["id"] == "A1"
    report = proc.last_anomaly_report
    assert isinstance(report, dict)
    assert report["decision"] == "allow"
    assert report["processable"] is True

    proc2 = Processor()
    out2 = proc2({"id": "A2", "amount": "bad", "meta": {"ok": True}})
    assert out2["id"] == "A2"
    report2 = proc2.last_anomaly_report
    assert report2["decision"] == "reject"
    assert report2["must_reject"] is True
    assert "amount" in report2["fields"]
