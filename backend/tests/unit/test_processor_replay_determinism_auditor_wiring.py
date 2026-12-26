# -*- coding: utf-8 -*-
"""Wiring tests for processor_replay_determinism_auditor in core/processor.py."""

import json

from auto_evolve.engine import feature_registry
from core.processor import Processor


def test_determinism_auditor_called_before_processing(monkeypatch, tmp_path):
    real_call = feature_registry.call
    seen = []

    def wrapped(name, *args, **kwargs):
        if name == "processor_replay_determinism_auditor":
            seen.append(args)
            return {"decision": "allow", "reasons": []}
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    payload = {"id": "A1", "amount": 12.5, "meta": {"ok": True}}
    result = proc(payload)
    assert result == payload
    assert len(seen) == 1
    assert len(seen[0]) == 6
    assert seen[0][0] == payload
    assert seen[0][4] == {"decision": "allow"}
    assert proc.last_determinism_audit == {"decision": "allow", "reasons": []}
    snapshot = tmp_path / "audit.json"
    snapshot.write_text(json.dumps(proc.last_determinism_audit), encoding="utf-8")
    assert json.loads(snapshot.read_text(encoding="utf-8"))["decision"] == "allow"


def test_determinism_auditor_fail_open(monkeypatch):
    real_call = feature_registry.call

    def wrapped(name, *args, **kwargs):
        if name == "processor_replay_determinism_auditor":
            raise RuntimeError("auditor down")
        return real_call(name, *args, **kwargs)

    monkeypatch.setattr(feature_registry, "call", wrapped)
    proc = Processor()
    result = proc({"id": "A2", "amount": 2.0, "meta": {"ok": True}})
    assert result == {"id": "A2", "amount": 2.0, "meta": {"ok": True}}
    assert proc.last_determinism_audit is None


def test_determinism_auditor_env_disable(monkeypatch):
    monkeypatch.setenv("YZT_REPLAY_DETERMINISM_AUDITOR", "0")
    proc = Processor()
    result = proc({"id": "A3", "amount": 3.0, "meta": {"ok": True}})
    assert result == {"id": "A3", "amount": 3.0, "meta": {"ok": True}}
    assert proc.last_determinism_audit is None


def test_determinism_auditor_real_registry_end_to_end():
    proc = Processor()
    out = proc({"id": "A4", "amount": 4.0, "meta": {"ok": True}})
    assert out == {"id": "A4", "amount": 4.0, "meta": {"ok": True}}
    assert isinstance(proc.last_determinism_audit, dict)
    assert proc.last_determinism_audit["decision"] == "allow"
    assert proc.last_determinism_audit["reasons"] == []

