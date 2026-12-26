# -*- coding: utf-8 -*-
"""Tests for the dual-mode task router (Hayek market vs Keynes hub)."""

from __future__ import annotations

from yanzhiti.runtime.task_router import Mode, TaskRouter, TaskSignal


def test_high_entropy_open_task_routes_to_hayek_market():
    r = TaskRouter()
    dec = r.decide(TaskSignal(task_id="t1", entropy=0.9, domain="research"))
    assert dec.mode is Mode.HAYEK
    assert "entropy" in dec.reason


def test_global_state_task_forced_to_keynes_hub():
    r = TaskRouter()
    dec = r.decide(TaskSignal(task_id="t1", entropy=0.95,
                              requires_global_state=True, domain="research"))
    assert dec.mode is Mode.KEYNES
    assert "global state" in dec.reason


def test_low_fault_tolerance_forced_to_hub():
    r = TaskRouter()
    # a low-entropy, low-fault-tolerance task (rigorous work) stays centralised
    dec = r.decide(TaskSignal(task_id="t1", entropy=0.1,
                              fault_tolerance=0.01, domain="research"))
    assert dec.mode is Mode.KEYNES
    assert "fault_tolerance" in dec.reason


def test_hub_only_domain_always_centralised():
    r = TaskRouter()
    for dom in ("finance", "energy", "trading", "health", "medical"):
        dec = r.decide(TaskSignal(task_id="t", entropy=0.99, domain=dom))
        assert dec.mode is Mode.KEYNES, dom
        assert "hub-only" in dec.reason


def test_low_entropy_defaults_to_fail_safe_hub():
    r = TaskRouter()
    dec = r.decide(TaskSignal(task_id="t1", entropy=0.1, domain="general"))
    assert dec.mode is Mode.KEYNES
    assert "fail-safe" in dec.reason


def test_force_mode_overrides_signals():
    r = TaskRouter()
    hayek = r.decide(TaskSignal(task_id="t", entropy=0.1,
                                domain="health", force_mode="hayek"))
    assert hayek.mode is Mode.HAYEK
    keynes = r.decide(TaskSignal(task_id="t", entropy=0.99,
                                 domain="research", force_mode="keynes"))
    assert keynes.mode is Mode.KEYNES


def test_operator_can_extend_hub_only_domains():
    r = TaskRouter(hub_only_domains={"legal"})
    dec = r.decide(TaskSignal(task_id="t", entropy=0.99, domain="legal"))
    assert dec.mode is Mode.KEYNES
