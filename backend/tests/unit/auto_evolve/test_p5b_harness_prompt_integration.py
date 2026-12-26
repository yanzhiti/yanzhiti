# -*- coding: utf-8 -*-
"""P5-B: harness variant -> production prompt integration tests."""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import harness_evolution as he

SPEC = {"name": "p5b_demo_cap", "capability": "demo capability for prompt test"}
SUFFIX = "\n## P5B-VARIANT-MARKER extra harness instruction\n"


def _write_registry(path: Path, variants):
    path.write_text(json.dumps({"variants": variants}, ensure_ascii=False), encoding="utf-8")


def _active_variant(variant_id="v-impl-1", target="impl", suffix=SUFFIX):
    return {
        "variant_id": variant_id,
        "status": "active",
        "target": target,
        "prompt_suffix": suffix,
        "baseline_prompt": "base",
        "prompt": "variant",
        "activated_ts": 10.0,
    }


def test_default_off_does_not_change_prompts(tmp_path, monkeypatch):
    registry = tmp_path / "variants.json"
    _write_registry(registry, [_active_variant()])
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION", raising=False)
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    impl_off = ff._gen_impl_prompt(SPEC)
    contract_off = ff._gen_contract_prompt(SPEC)
    assert SUFFIX not in impl_off
    assert SUFFIX not in contract_off

    # Explicit 0 must be byte-identical to unset default.
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "0")
    assert ff._gen_impl_prompt(SPEC) == impl_off
    assert ff._gen_contract_prompt(SPEC) == contract_off


def test_enabled_with_active_variant_applies_to_prompts(tmp_path, monkeypatch):
    registry = tmp_path / "variants.json"
    _write_registry(registry, [
        _active_variant("v-impl-1", "impl", "\nIMPL-VARIANT\n"),
        _active_variant("v-contract-1", "contract", "\nCONTRACT-VARIANT\n"),
    ])
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "0")
    impl_base = ff._gen_impl_prompt(SPEC)
    contract_base = ff._gen_contract_prompt(SPEC)

    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    impl_on = ff._gen_impl_prompt(SPEC)
    contract_on = ff._gen_contract_prompt(SPEC)
    assert impl_on == impl_base + "\nIMPL-VARIANT\n"
    assert contract_on == contract_base + "\nCONTRACT-VARIANT\n"


def test_unverified_or_rejected_variant_not_applied(tmp_path, monkeypatch):
    registry = tmp_path / "variants.json"
    _write_registry(registry, [
        _active_variant("v-cand", "impl", "\nCANDIDATE-MARKER\n") | {"status": "candidate"},
        _active_variant("v-rej", "impl", "\nREJECTED-MARKER\n") | {"status": "rejected"},
    ])
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    prompt = ff._gen_impl_prompt(SPEC)
    assert "CANDIDATE-MARKER" not in prompt
    assert "REJECTED-MARKER" not in prompt


def test_assay_rejects_negative_flip_and_control_degradation(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"ts": 1, "status": "seed"}\n', encoding="utf-8")
    registry = tmp_path / "variants.json"
    variant = {"variant_id": "v-bad", "target": "impl",
               "baseline_prompt": "base", "prompt": "variant"}

    def evaluator(prompt, case):
        b = bool(case.get("baseline_pass", True))
        if prompt == "variant":
            if case["id"] == "f1":
                return True  # fix 1
            if case["id"] == "c1":
                return False  # break 1 -> negative flip
            if case["id"] == "n1":
                return False  # control degraded
            return b
        return b

    failure_cases = [
        {"id": "f1", "baseline_pass": False, "variant_pass": True},
        {"id": "c1", "baseline_pass": True, "variant_pass": False},
    ]
    controls = [{"id": "n1", "baseline_pass": True, "variant_pass": False}]
    unseen = [{"id": "u1"}]
    res = he.evaluate_assay_variant(
        "v-bad", variant, failure_cases, controls, unseen,
        evaluator=evaluator, ledger_path=ledger, variants_path=registry)
    assert res["status"] == "rejected"
    assert res["activated"] is False
    assert "negative_flips" in res["reasons"]
    assert "negative_control_degraded" in res["reasons"]
    assert he.get_active_variant("impl", ledger_path=ledger,
                                 variants_path=registry) is None
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["status"] == "seed"
    assert [r["status"] for r in rows[1:]] == ["preregistered", "rejected"]


def test_assay_rejects_unseen_degradation(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    registry = tmp_path / "variants.json"
    variant = {"variant_id": "v-unseen", "target": "impl",
               "baseline_prompt": "base", "prompt": "variant"}

    def evaluator(prompt, case):
        if prompt == "variant":
            if case["id"] == "f1":
                return True
            if case["id"] == "u1":
                return False  # unseen regression
            return True
        return case["id"] != "f1"

    res = he.evaluate_assay_variant(
        "v-unseen", variant,
        [{"id": "f1", "baseline_pass": False, "variant_pass": True}],
        [{"id": "n1", "baseline_pass": True, "variant_pass": True}],
        [{"id": "u1", "baseline_pass": True, "variant_pass": False}],
        evaluator=evaluator, ledger_path=ledger, variants_path=registry)
    assert res["status"] == "rejected"
    assert "unseen_degraded" in res["reasons"]
    assert he.get_active_variant("impl", ledger_path=ledger,
                                 variants_path=registry) is None


def test_assay_accepts_writes_active_and_production_uses_it(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text('{"ts": 1, "status": "seed"}\n', encoding="utf-8")
    registry = tmp_path / "variants.json"
    variant = {"variant_id": "v-good", "target": "impl",
               "prompt_suffix": "\nGOOD-VARIANT\n",
               "baseline_prompt": "base", "prompt": "variant"}

    def evaluator(prompt, case):
        if prompt == "variant" and case["id"] == "f1":
            return True
        return case["id"] != "f1"

    res = he.evaluate_assay_variant(
        "v-good", variant,
        [{"id": "f1", "baseline_pass": False, "variant_pass": True},
         {"id": "f2", "baseline_pass": True, "variant_pass": True}],
        [{"id": "n1", "baseline_pass": True, "variant_pass": True}],
        [{"id": "u1", "baseline_pass": True, "variant_pass": True}],
        evaluator=evaluator, ledger_path=ledger, variants_path=registry)
    assert res["status"] == "active"
    assert res["activated"] is True
    assert res["metrics"]["negative_flips"] == 0
    assert res["metrics"]["unseen_breaks"] == 0
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["status"] == "seed"
    assert [r["status"] for r in rows[1:]] == ["preregistered", "active"]
    active = he.get_active_variant("impl", ledger_path=ledger, variants_path=registry)
    assert active and active["variant_id"] == "v-good"

    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    prompt = ff._gen_impl_prompt(SPEC)
    assert prompt.endswith("\nGOOD-VARIANT\n")


def test_rollback_env_restores_original_prompt(tmp_path, monkeypatch):
    registry = tmp_path / "variants.json"
    _write_registry(registry, [_active_variant()])
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    with_variant = ff._gen_impl_prompt(SPEC)
    assert SUFFIX in with_variant

    monkeypatch.setenv("YZT_HARNESS_EVOLUTION_ROLLBACK", "1")
    assert ff._gen_impl_prompt(SPEC) == with_variant.replace(SUFFIX, "")


def test_rollback_marker_and_delete_restore_original_prompt(tmp_path, monkeypatch):
    registry = tmp_path / "variants.json"
    _write_registry(registry, [_active_variant()])
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(registry))
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    base = ff._gen_impl_prompt(SPEC).replace(SUFFIX, "")
    assert SUFFIX in ff._gen_impl_prompt(SPEC)

    out = he.rollback_variant("v-impl-1", variants_path=registry)
    assert out["changed"] is True
    assert ff._gen_impl_prompt(SPEC) == base

    registry.unlink()
    assert ff._gen_impl_prompt(SPEC) == base


def test_ledger_active_variant_fallback(tmp_path, monkeypatch):
    ledger = tmp_path / "ledger.jsonl"
    row = _active_variant("v-ledger", "impl", "\nFROM-LEDGER\n")
    ledger.write_text(json.dumps(row) + "\n", encoding="utf-8")
    monkeypatch.setenv("YZT_HARNESS_VARIANTS_PATH", str(tmp_path / "missing.json"))
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_LEDGER", raising=False)
    monkeypatch.setenv("YZT_HARNESS_EVOLUTION", "1")
    monkeypatch.delenv("YZT_HARNESS_EVOLUTION_ROLLBACK", raising=False)
    # Pass ledger explicitly to avoid touching the real default ledger.
    turned = he.apply_prompt_variant("BASE", "impl", ledger_path=ledger)
    assert turned == "BASE\nFROM-LEDGER\n"
