# -*- coding: utf-8 -*-
"""P7-C tests: expanded dataset assets (contract tests, wiring snippets,
coevolve feedback/rollout merge) with leak-free splits and sanitization."""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.training import export_dataset


def _write_ledger(tmp_path: Path, rows: list[dict]) -> Path:
    p = tmp_path / "ledger.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return p


def _fixture(tmp_path: Path):
    features = tmp_path / "features"
    features.mkdir()
    tests = tmp_path / "tests"
    tests.mkdir()
    rows = []
    for i, (name, ts) in enumerate([("alpha_cap", 10.0), ("beta_cap", 20.0), ("gamma_cap", 30.0)]):
        impl = features / f"feat_{name}.py"
        impl.write_text(
            f"API_KEY = 'sk-expansionsecret123456'\n"
            f"def run(x):\n    return x\n", encoding="utf-8")
        t = tests / f"test_feat_{name}.py"
        t.write_text(
            f"from auto_evolve.engine import feature_registry\n"
            f"def test_{name}():\n"
            f"    got = feature_registry.call('{name}', 1)\n"
            f"    assert got == 1\n", encoding="utf-8")
        rows.append({
            "ts": ts, "round": i, "name": name,
            "spec": {"name": name, "capability": f"cap {name}",
                     "signature": "run(x)", "acceptance": "returns x", "consumer": "core/x.py"},
            "status": "adopted", "negative_flips": 0,
            "contract_cases": [{"args": [1], "expect": 1}],
            "files": [str(impl.relative_to(tmp_path))],
        })
    rows.append({
        "ts": 15.0, "round": 7, "name": "alpha_cap",
        "spec": {"name": "alpha_cap"}, "status": "rejected",
        "reason": "selfcheck failed", "attempts_impl": 2, "selfcheck_failures": [2, 0],
        "files": [],
    })
    ledger = _write_ledger(tmp_path, rows)
    wiring = {
        "alpha_cap": [{"file": "core/x.py", "line": 10,
                       "snippet": "feature_registry.call('alpha_cap', data)\nreturn result"}],
        "beta_cap": [{"file": "core/y.py", "line": 20,
                      "snippet": "feature_registry.call('beta_cap', data)\nreturn result"}],
    }
    return ledger, features, tests, wiring


def _patch_assets(monkeypatch, wiring, tests_dir, tmp_path):
    monkeypatch.setattr(export_dataset, "TEST_ASSET_DIRS", (tests_dir,))
    monkeypatch.setattr(export_dataset, "_TEST_CALL_CACHE", {})
    monkeypatch.setattr(export_dataset, "collect_wiring_snippets",
                        lambda consumer_files=None, root=None: wiring)
    return (tmp_path / "missing_feedback.jsonl", tmp_path / "missing_rollout.jsonl")


def test_collect_wiring_snippets_parses_call_context(tmp_path):
    consumer = tmp_path / "core" / "router.py"
    consumer.parent.mkdir(parents=True)
    consumer.write_text(
        "def route(data):\n"
        "    result = default()\n"
        "    plan = feature_registry.call('cap_x', data)\n"
        "    return plan or result\n", encoding="utf-8")
    got = export_dataset.collect_wiring_snippets(("core/router.py",), root=tmp_path)
    assert "cap_x" in got and len(got["cap_x"]) == 1
    entry = got["cap_x"][0]
    assert entry["file"] == "core/router.py"
    assert entry["line"] == 3
    assert "feature_registry.call('cap_x', data)" in entry["snippet"]
    assert "def route(data):" in entry["snippet"]


def test_expanded_export_adds_contract_test_and_wiring_samples(tmp_path, monkeypatch):
    ledger, features, tests, wiring = _fixture(tmp_path)
    fb, ro = _patch_assets(monkeypatch, wiring, tests, tmp_path)
    out = tmp_path / "out"
    manifest = export_dataset.export_dataset(
        ledger, features, out, val_ratio=0.34,
        include_repo_assets=True, feedback_path=fb, rollout_path=ro)
    recs = [json.loads(l) for l in (out / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    kinds = [r["meta"].get("sample_kind") for r in recs]
    assert "contract_test" in kinds
    assert "wiring" in kinds
    assert manifest["source_distribution"]["contract_test"] == 3
    assert manifest["source_distribution"]["wiring"] == 2
    assert manifest["source_distribution"]["adopted_impl"] == 3
    assert manifest["source_distribution"]["repo_assets_scanned"] is True
    # deep search: expanded split still leak-free
    assert manifest["splits"]["no_leak"] is True
    val_caps = set(manifest["splits"]["val_capabilities"])
    train_caps = set(manifest["splits"]["train_capabilities"])
    assert val_caps.isdisjoint(train_caps)
    assert "gamma_cap" in val_caps
    # wiring prompt must not leak the answer snippet
    wire_samples = [r for r in recs if r["meta"].get("sample_kind") == "wiring"]
    assert wire_samples
    for w in wire_samples:
        assert "return result" not in w["prompt"]
        assert "feature_registry.call(" in w["completion"]
        assert "return result" in w["completion"]
        assert w["label"] == "positive"
    # secret still sanitized in expanded samples
    text = (out / "dataset.jsonl").read_text(encoding="utf-8")
    assert "sk-expansionsecret123456" not in text
    assert "<REDACTED_SECRET>" in text or "API_KEY" not in text


def test_export_merges_coevolve_feedback_and_rollout_pairs(tmp_path, monkeypatch):
    ledger, features, tests, wiring = _fixture(tmp_path)
    fb, _ = _patch_assets(monkeypatch, wiring, tests, tmp_path)
    feedback = tmp_path / "feedback.jsonl"
    feedback.write_text(
        json.dumps({"id": "fb-win-1", "capability": "alpha_cap", "label": "adapter_win",
                    "weight": 1.25, "prompt": "prompt win", "completion": "def run(x): return x",
                    "meta": {"vel_weight": 1.25}}) + "\n"
        + json.dumps({"id": "fb-loss-1", "capability": "beta_cap", "label": "negative",
                      "weight": 1.2, "prompt": "prompt loss", "chosen": "good",
                      "rejected": "bad"}) + "\n",
        encoding="utf-8")
    rollout = tmp_path / "rollout_pairs.jsonl"
    rollout.write_text(
        json.dumps({"task": {"id": "r1", "capability": "gamma_cap", "prompt": "prompt rollout win",
                             "meta": {"ts": 40.0, "selfcheck_failures": [3, 1]}},
                    "base_output": "bad", "adapter_output": "def run(x): return x",
                    "base_pass": False, "adapter_pass": True}) + "\n"
        + json.dumps({"task": {"id": "r2", "capability": "alpha_cap", "prompt": "prompt rollout loss",
                               "meta": {"ts": 12.0}},
                      "base_output": "def run(x): return x", "adapter_output": "bad",
                      "base_pass": True, "adapter_pass": False}) + "\n"
        + json.dumps({"task": {"id": "r3", "capability": "beta_cap", "prompt": "prompt tie",
                               "meta": {"ts": 13.0}},
                      "base_output": "def run(x): return x", "adapter_output": "def run(x): return x",
                      "base_pass": True, "adapter_pass": True}) + "\n",
        encoding="utf-8")
    out = tmp_path / "out"
    manifest = export_dataset.export_dataset(
        ledger, features, out, val_ratio=0.34,
        include_repo_assets=True, feedback_path=feedback, rollout_path=rollout)
    assert manifest["source_distribution"]["feedback_merged"] == 4
    assert manifest["source_distribution"]["rollout_pairs_read"] == 3
    assert manifest["filters"]["feedback_skipped"] >= 1
    recs = [json.loads(l) for l in (out / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    fb_rows = [r for r in recs if str(r["meta"].get("source", "")).startswith("coevolve")]
    assert len(fb_rows) == 4
    wins = [r for r in fb_rows if r["label"] == "positive"]
    losses = [r for r in fb_rows if r["label"] == "preference"]
    assert len(wins) == 2 and len(losses) == 2
    assert all("completion" in r for r in wins)
    assert all(r["chosen"] and r["rejected"] for r in losses)
    # rollout win gets VEL-like weight > 1
    rollout_win = [r for r in wins if r["meta"].get("source") == "coevolve_rollout"][0]
    assert rollout_win["weight"] > 1.0
    # no leakage still holds with merged rows
    assert manifest["splits"]["no_leak"] is True
    for r in recs:
        if r["capability"] in set(manifest["splits"]["val_capabilities"]):
            assert r["split"] == "val"
        else:
            assert r["split"] == "train"


def test_feedback_merge_is_idempotent_via_dedupe(tmp_path, monkeypatch):
    ledger, features, tests, wiring = _fixture(tmp_path)
    fb, ro = _patch_assets(monkeypatch, wiring, tests, tmp_path)
    feedback = tmp_path / "feedback.jsonl"
    feedback.write_text(
        json.dumps({"capability": "alpha_cap", "label": "adapter_win", "prompt": "p",
                    "completion": "c1", "weight": 1.0}) + "\n", encoding="utf-8")
    # duplicate line in same file should be deduped
    with feedback.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"capability": "alpha_cap", "label": "adapter_win",
                             "prompt": "p", "completion": "c1", "weight": 1.0}) + "\n")
    out = tmp_path / "out"
    m = export_dataset.export_dataset(ledger, features, out, include_repo_assets=True,
                                      feedback_path=feedback, rollout_path=ro)
    assert m["source_distribution"]["feedback_merged"] == 1
    assert m["filters"]["filtered_duplicate"] >= 1
