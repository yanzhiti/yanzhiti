# -*- coding: utf-8 -*-
"""P7-A tests: RSI dataset export, sanitization, leak-free split, LoRA budget
guards, and the eval promotion gate (synthetic data; no network / no real GPU)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from auto_evolve.training import eval_adapter, export_dataset, lora_sft


def _write_ledger(tmp_path: Path, rows: list[dict]) -> Path:
    p = tmp_path / "ledger.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return p


def _make_feature(tmp_path: Path, feature_dir: Path, name: str, body: str) -> str:
    feature_dir.mkdir(parents=True, exist_ok=True)
    f = feature_dir / f"feat_{name}.py"
    f.write_text(body, encoding="utf-8")
    return str(f.relative_to(tmp_path))


def _synthetic(tmp_path: Path):
    feature_dir = tmp_path / "features"
    rows = []
    for i, (name, ts) in enumerate([("alpha_cap", 100.0), ("beta_cap", 200.0), ("gamma_cap", 300.0)]):
        rel = _make_feature(
            tmp_path, feature_dir, name,
            f"KEY = 'sk-abcdef1234567890'\n"
            f"PATH = 'C:\\\\Users\\\\secretuser\\\\project\\\\{name}.py'\n"
            f"def run(x):\n"
            f"    return x\n",
        )
        rows.append({
            "ts": ts, "round": i, "name": name,
            "spec": {"name": name, "capability": f"cap {name}",
                     "acceptance": f"accept {name}", "consumer": "test"},
            "status": "adopted",
            "repeated_runs": 1, "negative_flips": 0,
            "behavior_rubric": ["deterministic"],
            "contract_cases": [{"args": [1], "expect": 1}],
            "files": [rel],
        })
    # rejected counterpart for beta_cap with selfcheck failures
    rows.append({
        "ts": 190.0, "round": 3, "name": "beta_cap",
        "spec": {"name": "beta_cap", "capability": "cap beta_cap"},
        "status": "rejected", "reason": "acceptance failed; key sk-zzzz999999999999",
        "attempts_impl": 3, "selfcheck_failures": [3, 1, 0],
        "files": [],
    })
    # progress sample on gamma_cap (adopted record 2 attempts, failures decreasing) -> use rejected first
    rows.append({
        "ts": 250.0, "round": 4, "name": "gamma_cap",
        "spec": {"name": "gamma_cap", "capability": "cap gamma_cap"},
        "status": "rejected", "reason": "partial",
        "attempts_impl": 2, "selfcheck_failures": [2, 1],
        "files": [str(Path("features") / "feat_gamma_cap.py")],
    })
    # duplicate adopted for alpha (dedupe)
    rows.append(dict(rows[0]))
    ledger = _write_ledger(tmp_path, rows)
    return ledger, feature_dir


def test_export_fields_labels_and_dedupe(tmp_path):
    ledger, feature_dir = _synthetic(tmp_path)
    out = tmp_path / "out"
    manifest = export_dataset.export_dataset(ledger, feature_dir, out, val_ratio=0.34)
    recs = [json.loads(l) for l in (out / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    assert recs
    labels = {r["label"] for r in recs}
    assert "positive" in labels
    assert "preference" in labels
    assert "progress" in labels
    for r in recs:
        assert r["split"] in ("train", "val")
        assert r["weight"] > 0
        assert r["prompt"].startswith("# Capability:")
        if r["label"] == "preference":
            assert r["chosen"] and r["rejected"]
        else:
            assert "def run" in r["completion"]
    # duplicate adopted alpha record deduped
    assert manifest["filters"]["filtered_duplicate"] >= 1
    pos = [r for r in recs if r["label"] == "positive" and r["capability"] == "alpha_cap"]
    assert len(pos) == 1
    # progress weight >= 1 and preference weight > 1
    prog = [r for r in recs if r["label"] == "progress"]
    assert prog and all(r["weight"] >= 1.0 for r in prog)
    pref = [r for r in recs if r["label"] == "preference"]
    assert pref and all(r["weight"] > 1.0 for r in pref)
    # manifest hash reproducible
    assert len(manifest["dataset_hash"]) == 64
    assert manifest["counts"]["total"] == len(recs)


def test_export_sanitizes_secrets_and_abs_paths(tmp_path):
    ledger, feature_dir = _synthetic(tmp_path)
    out = tmp_path / "out"
    export_dataset.export_dataset(ledger, feature_dir, out)
    text = (out / "dataset.jsonl").read_text(encoding="utf-8")
    assert "sk-abcdef1234567890" not in text
    assert "sk-zzzz999999999999" not in text
    assert "C:\\Users\\secretuser" not in text
    assert "secretuser" not in text
    recs = [json.loads(l) for l in text.splitlines() if l.strip()]
    assert any("<REDACTED_SECRET>" in (r.get("completion", "") + r.get("prompt", "")) for r in recs)
    assert any("<ABS_PATH>" in r.get("completion", "") for r in recs)


def test_export_split_grouped_by_latest_time_no_leak(tmp_path):
    ledger, feature_dir = _synthetic(tmp_path)
    out = tmp_path / "out"
    manifest = export_dataset.export_dataset(ledger, feature_dir, out, val_ratio=0.34)
    assert manifest["splits"]["no_leak"] is True
    assert manifest["splits"]["leak"] == []
    val_caps = set(manifest["splits"]["val_capabilities"])
    train_caps = set(manifest["splits"]["train_capabilities"])
    assert val_caps.isdisjoint(train_caps)
    # latest capability gamma_cap must be in val
    assert "gamma_cap" in val_caps
    recs = [json.loads(l) for l in (out / "dataset.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in recs:
        if r["capability"] in val_caps:
            assert r["split"] == "val"
        else:
            assert r["split"] == "train"


def test_export_insufficient_samples_is_honest(tmp_path):
    out = tmp_path / "out"
    empty_ledger = _write_ledger(tmp_path, [])
    m = export_dataset.export_dataset(empty_ledger, tmp_path / "features", out)
    assert m["counts"]["total"] == 0
    assert m["insufficient"] is True
    assert m["splits"]["no_leak"] is True
    # one adopted only -> still insufficient, no fabrication
    rel = _make_feature(tmp_path, tmp_path / "features", "solo", "def run():\n    return 1\n")
    ledger = _write_ledger(tmp_path, [{
        "ts": 1.0, "name": "solo", "spec": {"name": "solo", "capability": "c"},
        "status": "adopted", "negative_flips": 0, "files": [rel],
    }])
    m2 = export_dataset.export_dataset(ledger, tmp_path / "features", tmp_path / "out2")
    assert m2["counts"]["adopted_total"] == 1
    assert m2["counts"]["by_label"]["positive"] == 1
    assert m2["insufficient"] is True


def test_train_config_budget_clamps():
    cfg = lora_sft.TrainConfig(model="m", data="d.jsonl", out="o",
                               r=32, max_len=4096, epochs=9, max_steps=999, max_seconds=0)
    eff, warnings = lora_sft.normalize_config(cfg)
    assert eff.r == 8
    assert eff.max_len == 1024
    assert eff.epochs == 2
    assert eff.max_steps == 200
    assert eff.max_seconds > 0
    assert len(warnings) >= 4
    with pytest.raises(ValueError):
        lora_sft.normalize_config(lora_sft.TrainConfig(model="m", data="d", out="o", max_steps=0))
    assert lora_sft.effective_steps(100, eff) == 200
    assert lora_sft.effective_steps(3, lora_sft.TrainConfig(model="m", data="d", out="o", max_steps=10, epochs=2)) == 6


def test_train_with_fake_trainer_records_budget_meta(tmp_path):
    data = tmp_path / "train.jsonl"
    data.write_text(json.dumps({"id": "1", "prompt": "p", "completion": "c", "weight": 1.0}) + "\n"
                    + json.dumps({"id": "2", "prompt": "p2", "chosen": "c2", "rejected": "r", "label": "preference"}) + "\n",
                    encoding="utf-8")
    seen = {}

    def fake_factory(**kwargs):
        seen.update(kwargs)
        steps = kwargs["steps"]
        return {"steps": steps, "losses": [{"step": i + 1, "loss": 1.0 / (i + 1)} for i in range(steps)],
                "device": "fake-xpu", "stopped_reason": "max_steps_reached"}

    cfg = lora_sft.TrainConfig(model="fake", data=str(data), out=str(tmp_path / "adapter"),
                               max_steps=5, max_len=2048, epochs=5, r=16)
    meta = lora_sft.train(cfg, trainer_factory=fake_factory)
    assert seen["config"].max_len == 1024
    assert seen["config"].epochs == 2
    assert seen["config"].r == 8
    assert meta["steps"] == 4  # 2 examples * 2 epochs < max_steps 5
    assert meta["hf_trained"] is True
    assert meta["smoke"] is False
    assert len(meta["data_hash"]) == 64
    assert (tmp_path / "adapter" / "meta.json").exists()
    assert json.loads((tmp_path / "adapter" / "loss.json").read_text(encoding="utf-8"))[0]["loss"] == 1.0


def test_train_model_unavailable_no_smoke_is_reported(tmp_path):
    data = tmp_path / "train.jsonl"
    data.write_text(json.dumps({"id": "1", "prompt": "p", "completion": "c"}) + "\n", encoding="utf-8")
    bad = tmp_path / "tinyllama_placeholder"
    bad.mkdir()
    (bad / "config.json").write_text("{}", encoding="utf-8")
    (bad / "pytorch_model.bin").write_bytes(b"")
    info = lora_sft.resolve_model(str(bad), cache_dir=tmp_path / "cache", allow_download=False)
    assert info["ok"] is False
    assert info["placeholder_detected"] is True

    cfg = lora_sft.TrainConfig(model=str(bad), data=str(data), out=str(tmp_path / "out"),
                               allow_download=False, smoke_if_unavailable=False)
    meta = lora_sft.train(cfg, cache_dir=tmp_path / "cache")
    assert meta["hf_trained"] is False
    assert meta["smoke"] is False
    assert meta["steps"] == 0
    assert "placeholder" in meta["stopped_reason"] or "unavailable" in meta["stopped_reason"]


def _task(tid, must=("def run",)):
    ref = "def run(x):\n    return x\n" * 3
    return {"id": tid, "capability": "cap", "prompt": "p", "reference": ref,
            "checks": {"must_contain": list(must), "forbidden": ["NotImplementedError"], "min_len": 5},
            "meta": {}}


def test_eval_gate_rejects_regression_with_negative_flip():
    tasks = [_task("t1"), _task("t2")]
    base = {"t1": "def run(x):\n    return x", "t2": "def run(x):\n    return x"}
    adapter = {"t1": "def run(x):\n    return x", "t2": "def run(x):\n    raise NotImplementedError"}
    rep = eval_adapter.evaluate_pair(tasks, lambda t: base[t["id"]], lambda t: adapter[t["id"]])
    assert rep["promotion"] == "rejected"
    assert rep["negative_flip_count"] == 1
    assert rep["production_replaced"] is False


def test_eval_gate_rejects_no_improvement():
    tasks = [_task("t1"), _task("t2")]
    ans = {"t1": "def run(x):\n    return x", "t2": "def run(x):\n    return x"}
    rep = eval_adapter.evaluate_pair(tasks, lambda t: ans[t["id"]], lambda t: ans[t["id"]])
    assert rep["promotion"] == "rejected"
    assert rep["negative_flip_count"] == 0
    assert rep["promotion"] != "candidate"


def test_eval_gate_accepts_improvement_without_regression():
    tasks = [_task("t1"), _task("t2")]
    base = {"t1": "def run(x):\n    return x", "t2": "bad output"}
    adapter = {"t1": "def run(x):\n    return x", "t2": "def run(x):\n    return x + 1"}
    rep = eval_adapter.evaluate_pair(tasks, lambda t: base[t["id"]], lambda t: adapter[t["id"]])
    assert rep["promotion"] == "candidate"
    assert rep["delta_pass"] == 1
    assert rep["negative_flip_count"] == 0
    assert rep["production_replaced"] is False
    assert rep["improved"] == ["t2"]


def test_eval_adapter_answers_mode_from_val_file(tmp_path):
    p = tmp_path / "val.jsonl"
    rec = {"id": "v1", "capability": "cap", "prompt": "p",
           "completion": "def run(x):\n    return x\n",
           "checks": {"must_contain": ["def run"], "forbidden": [], "min_len": 5}}
    p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    rep = eval_adapter.evaluate_adapter(p, {"v1": "nothing"}, {"v1": "def run(x): return x"})
    assert rep["evaluated"] is True
    assert rep["promotion"] == "candidate"
    assert rep["mode"] == "answers"
