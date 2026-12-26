# -*- coding: utf-8 -*-
"""P7-D tests: completion-only loss masking, LoRA dropout/lr/r knobs, kind
sampling balance, per-kind eval breakdown, recipe selection gate."""
from __future__ import annotations

import json
from pathlib import Path

from auto_evolve.training import eval_adapter, lora_sft, recipe_search


def test_build_token_labels_masks_prompt_only():
    ids, labels = lora_sft.build_token_labels([1, 2, 3], [4, 5])
    assert ids == [1, 2, 3, 4, 5]
    assert labels == [-100, -100, -100, 4, 5]


class _FakeTok:
    eos_token = "<eos>"
    eos_token_id = 99

    def __call__(self, text, add_special_tokens=False):
        # one token per character-ish deterministic ids
        return {"input_ids": [ord(c) % 50 + 1 for c in text]}


def test_build_aligned_example_truncates_prompt_first_preserving_completion():
    tok = _FakeTok()
    prompt = "P" * 500
    completion = "C" * 10
    ids, labels = lora_sft.build_aligned_example(tok, prompt, completion, max_len=64)
    assert len(ids) == len(labels) <= 64
    masked = sum(1 for x in labels if x == -100)
    kept = [x for x in labels if x != -100]
    assert masked >= 1 and len(kept) >= 8
    assert labels[:masked] == [-100] * masked
    assert labels[masked:] == kept
    # all completion labels unmasked and come after prompt
    assert len(kept) > 0


def test_build_step_schedule_balances_wiring_down():
    examples = ([{"kind": "impl"}] * 10 + [{"kind": "contract_test"}] * 10
                + [{"kind": "wiring"}] * 22)
    sched = lora_sft.build_step_schedule(examples, 200, kind_balance=True, seed=7)
    assert len(sched) == 200
    wiring_hits = sum(1 for i in sched if examples[i]["kind"] == "wiring")
    # raw share 22/42=52%; weighted with wiring=0.5 and normalization should be lower
    assert wiring_hits < 100
    assert sched == lora_sft.build_step_schedule(examples, 200, kind_balance=True, seed=7)
    uniform = lora_sft.build_step_schedule(examples, 200, kind_balance=False)
    assert uniform[:5] == [0, 1, 2, 3, 4]


def test_normalize_config_accepts_r4_clamps_dropout_lr():
    cfg = lora_sft.TrainConfig(model="m", data="d", out="o", r=16, lr=5e-2,
                               lora_dropout=0.9, max_len=128)
    eff, warns = lora_sft.normalize_config(cfg)
    assert eff.r == 8          # r=16 not in allowed {4,8} -> clamped to 8
    assert eff.lr == 2e-5
    assert eff.lora_dropout == 0.5
    assert warns
    cfg4 = lora_sft.TrainConfig(model="m", data="d", out="o", r=4, lr=1e-5,
                                lora_dropout=0.1, max_len=128)
    eff4, warns4 = lora_sft.normalize_config(cfg4)
    assert eff4.r == 4
    assert eff4.lr == 1e-5
    assert eff4.lora_dropout == 0.1
    assert warns4 == []


def test_train_records_recipe_fields_with_fake_trainer(tmp_path):
    data = tmp_path / "train.jsonl"
    rows = []
    for i, kind in enumerate(["impl", "impl", "contract_test", "wiring"]):
        rows.append(json.dumps({
            "id": f"x{i}", "prompt": f"p{i}",
            "completion": "def run(): return 1",
            "meta": {"sample_kind": kind},
        }))
    data.write_text("\n".join(rows) + "\n", encoding="utf-8")
    seen = {}

    def fake(**kwargs):
        seen["examples"] = kwargs["examples"]
        return {"steps": 2, "losses": [{"step": 1, "loss": 1.0}], "device": "fake",
                "kind_counts": {"impl": 2, "contract_test": 1, "wiring": 1},
                "schedule_kind_counts": {"impl": 1, "wiring": 1}}

    cfg = lora_sft.TrainConfig(model="m", data=str(data), out=str(tmp_path / "out"),
                               r=4, lr=1e-5, lora_dropout=0.1, max_steps=5)
    meta = lora_sft.train(cfg, trainer_factory=fake)
    kinds = sorted(ex["kind"] for ex in seen["examples"])
    assert kinds == ["contract_test", "impl", "impl", "wiring"]
    assert meta["r"] == 4
    assert meta["lr"] == 1e-5
    assert meta["lora_dropout"] == 0.1
    assert meta["kind_counts"]["wiring"] == 1
    assert meta["schedule_kind_counts"]["wiring"] == 1
    assert meta["loss_only_completion"] is True


def test_eval_pair_reports_per_kind_breakdown():
    def task(tid, kind):
        return {"id": tid, "capability": "c", "kind": kind, "prompt": "p",
                "reference": "def run(x): return x",
                "checks": {"must_contain": ["def run"], "forbidden": [], "min_len": 3},
                "meta": {"sample_kind": kind}}

    tasks = [task("i1", "impl"), task("i2", "impl"),
             task("t1", "contract_test"), task("w1", "wiring"), task("w2", "wiring")]
    base = {"i1": "ok-def run", "i2": "ok-def run", "t1": "ok-def run",
            "w1": "ok-def run", "w2": "bad"}
    adapter = {"i1": "ok-def run", "i2": "bad", "t1": "ok-def run",
               "w1": "ok-def run", "w2": "ok-def run"}
    rep = eval_adapter.evaluate_pair(tasks, lambda t: base[t["id"]], lambda t: adapter[t["id"]])
    pk = rep["per_kind"]
    assert pk["impl"]["base_pass"] == 2 and pk["impl"]["adapter_pass"] == 1
    assert pk["impl"]["negative_flips"] == 1
    assert pk["wiring"]["base_pass"] == 1 and pk["wiring"]["adapter_pass"] == 2
    assert pk["wiring"]["delta_pass"] == 1
    assert pk["contract_test"]["delta_pass"] == 0
    assert rep["negative_flip_count"] == 1
    assert rep["promotion"] == "rejected"
    assert "base_per_kind" in rep and "adapter_per_kind" in rep


def _result(name, base_pass, adapt_pass, flips):
    return {
        "name": name, "evaluated": True,
        "base_pass": base_pass, "adapter_pass": adapt_pass,
        "delta_pass": adapt_pass - base_pass,
        "negative_flip_count": flips, "adapter_latency_ms": 100.0,
    }


def test_select_best_requires_improvement_and_zero_flips():
    r_only_reg = [_result("A", 9, 8, 2), _result("B", 9, 9, 0)]
    sel = recipe_search.select_best(r_only_reg)
    assert sel["promotion"] == "rejected"
    assert sel["selected"] is None
    assert sel["best_rejected"] == "B"

    r_candidate = [_result("A", 9, 8, 2), _result("B", 9, 10, 0), _result("C", 9, 11, 1)]
    sel2 = recipe_search.select_best(r_candidate)
    assert sel2["promotion"] == "candidate"
    assert sel2["selected"] == "B"
    assert sel2["production_replaced"] is False

    sel3 = recipe_search.select_best([{"name": "A", "evaluated": False}])
    assert sel3["promotion"] == "rejected"


def test_run_recipe_search_candidate_and_ledger_append(tmp_path):
    data = tmp_path / "train.jsonl"
    data.write_text(json.dumps({"prompt": "p", "completion": "c"}) + "\n", encoding="utf-8")
    val = tmp_path / "val.jsonl"
    val.write_text("", encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"

    def train_fn(cfg):
        Path(cfg.out).mkdir(parents=True, exist_ok=True)
        return {"steps": cfg.max_steps, "elapsed_sec": 1.0, "device": "fake",
                "hf_trained": True, "lr": cfg.lr, "r": cfg.r,
                "lora_dropout": cfg.lora_dropout}

    def eval_fn(out_dir):
        if out_dir.name.endswith("A"):
            return {"evaluated": True, "promotion": "rejected",
                    "base": {"total": 21, "pass": 9, "pass_rate": 0.4286},
                    "adapter": {"total": 21, "pass": 4, "pass_rate": 0.1905},
                    "delta_pass": -5, "negative_flip_count": 6,
                    "per_kind": {"impl": {"delta_pass": 0}}}
        if out_dir.name.endswith("B"):
            return {"evaluated": True, "promotion": "candidate",
                    "base": {"total": 21, "pass": 9, "pass_rate": 0.4286},
                    "adapter": {"total": 21, "pass": 11, "pass_rate": 0.5238},
                    "delta_pass": 2, "negative_flip_count": 0,
                    "per_kind": {"impl": {"delta_pass": 1}}}
        return {"evaluated": True, "promotion": "rejected",
                "base": {"total": 21, "pass": 9}, "adapter": {"total": 21, "pass": 8},
                "delta_pass": -1, "negative_flip_count": 1, "per_kind": {}}

    rep = recipe_search.run_recipe_search(
        data, val, "fake-model", tmp_path / "out", ["A", "B", "C"],
        train_fn=train_fn, eval_fn=eval_fn, ledger_path=ledger)
    assert rep["selection"]["promotion"] == "candidate"
    assert rep["selection"]["selected"] == "B"
    assert len(rep["results"]) == 3
    assert (tmp_path / "out" / "recipe_search_report.json").exists()
    rows = [json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 1 and rows[0]["status"] == "candidate"
    assert rows[0]["selected"] == "B"
    assert rows[0]["production_replaced"] is False
    # append-only second run appends a second row without rewriting first
    before = ledger.read_bytes()
    recipe_search.run_recipe_search(
        data, val, "fake-model", tmp_path / "out", ["A", "B", "C"],
        train_fn=train_fn, eval_fn=eval_fn, ledger_path=ledger)
    after = ledger.read_bytes()
    assert after.startswith(before)
    assert len([l for l in after.decode().splitlines() if l.strip()]) == 2
