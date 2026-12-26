# -*- coding: utf-8 -*-
"""P7-D: bounded LoRA recipe search with base-vs-adapter val gating."""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Callable

from auto_evolve.training import eval_adapter, lora_sft

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = str(Path.home() / ".yanzhiti" / "models" / "Qwen2.5-0.5B-Instruct")
DEFAULT_DATA_DIR = ROOT / "auto_evolve" / "engine" / "data" / "rsi_dataset"
DEFAULT_OUT_ROOT = DEFAULT_DATA_DIR / "recipes_p7d"
DEFAULT_LEDGER = ROOT / "auto_evolve" / "engine" / "data" / "coevolution_ledger.jsonl"

RECIPES: dict[str, dict[str, Any]] = {
    "A": {"r": 8, "lr": 2e-5, "lora_dropout": 0.05, "max_steps": 30, "max_len": 512},
    "B": {"r": 4, "lr": 1e-5, "lora_dropout": 0.05, "max_steps": 20, "max_len": 512},
    "C": {"r": 8, "lr": 5e-5, "lora_dropout": 0.10, "max_steps": 20, "max_len": 512},
}


def build_config(name: str, recipe: dict[str, Any], model: str, data: Path,
                 out_dir: Path, max_seconds: float = 180.0) -> lora_sft.TrainConfig:
    return lora_sft.TrainConfig(
        model=model, data=str(data), out=str(out_dir),
        r=int(recipe.get("r", 8)), lr=float(recipe.get("lr", 2e-5)),
        lora_dropout=float(recipe.get("lora_dropout", 0.05)),
        max_steps=int(recipe.get("max_steps", 20)),
        max_len=int(recipe.get("max_len", 512)),
        max_seconds=max_seconds, epochs=1, kind_balance=bool(recipe.get("kind_balance", True)),
        checkpoint_every=int(recipe.get("checkpoint_every", 0)),
        allow_download=False, smoke_if_unavailable=False,
    )


def select_best(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Pick best recipe; candidate only if delta_pass>0 and negative_flips==0."""
    evaluated = [r for r in results if r.get("evaluated")]
    if not evaluated:
        return {"selected": None, "promotion": "rejected",
                "reasons": ["no evaluated recipes"], "production_replaced": False}
    candidates = [
        r for r in evaluated
        if int(r.get("delta_pass") or 0) > 0 and int(r.get("negative_flip_count") or 0) == 0
    ]
    if candidates:
        best = max(candidates, key=lambda r: (
            int(r.get("adapter_pass") or 0), -int(r.get("negative_flip_count") or 0),
            -float(r.get("adapter_latency_ms") or 0.0)))
        return {"selected": best.get("name"), "promotion": "candidate",
                "reasons": [f"{best.get('name')} improved pass {best.get('base_pass')}->{best.get('adapter_pass')} with 0 negative flips"],
                "production_replaced": False, "best": best.get("name")}
    best = max(evaluated, key=lambda r: (
        int(r.get("delta_pass") or 0), -int(r.get("negative_flip_count") or 0),
        int(r.get("adapter_pass") or 0), int(r.get("base_pass") or 0),
        -float(r.get("adapter_latency_ms") or 0.0)))
    reasons = ["no recipe achieved delta_pass>0 with negative_flips==0"]
    for r in evaluated:
        reasons.append(f"{r.get('name')}: delta_pass={r.get('delta_pass')} neg_flips={r.get('negative_flip_count')}")
    return {"selected": None, "best_rejected": best.get("name"), "promotion": "rejected",
            "reasons": reasons, "production_replaced": False, "best": best.get("name")}


def _make_hf_eval(val_path: Path, model: str, max_new_tokens: int) -> Callable[[Path], dict[str, Any]]:
    tasks = eval_adapter.load_tasks(val_path)
    base_answers: dict[str, str] = {}

    def _release() -> None:
        try:
            import gc
            import torch
            gc.collect()
            if hasattr(torch, "xpu") and torch.xpu.is_available():
                torch.xpu.empty_cache()
        except Exception:
            pass

    def evaluate(adapter_dir: Path) -> dict[str, Any]:
        if not base_answers and tasks:
            base_gen = eval_adapter._hf_generator(model, None, max_new_tokens)
            for t in tasks:
                try:
                    base_answers[t["id"]] = str(base_gen(t) or "")
                except Exception:
                    base_answers[t["id"]] = ""
            del base_gen
            _release()
        adapter_gen = eval_adapter._hf_generator(model, str(adapter_dir), max_new_tokens)
        report = eval_adapter.evaluate_pair(
            tasks, lambda t: base_answers.get(t["id"], ""), adapter_gen)
        report["mode"] = "hf"
        report["data"] = val_path.name
        del adapter_gen
        _release()
        return report

    return evaluate


def run_recipe_search(data: Path = DEFAULT_DATA_DIR / "train.jsonl",
                      val: Path = DEFAULT_DATA_DIR / "val.jsonl",
                      model: str = DEFAULT_MODEL,
                      out_root: Path = DEFAULT_OUT_ROOT,
                      recipe_names: list[str] | None = None,
                      max_total_seconds: float = 600.0,
                      max_seconds_each: float = 180.0,
                      max_new_tokens: int = 64,
                      train_fn: Callable[[lora_sft.TrainConfig], dict[str, Any]] | None = None,
                      eval_fn: Callable[[Path], dict[str, Any]] | None = None,
                      ledger_path: Path | None = DEFAULT_LEDGER) -> dict[str, Any]:
    names = recipe_names or list(RECIPES.keys())
    out_root.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    evaluate = eval_fn or _make_hf_eval(val, model, max_new_tokens)
    trainer = train_fn or (lambda cfg: lora_sft.train(cfg))
    results: list[dict[str, Any]] = []
    for name in names:
        if name not in RECIPES:
            continue
        elapsed_total = time.monotonic() - started
        if elapsed_total >= max_total_seconds:
            results.append({"name": name, "evaluated": False, "skipped": "total_time_budget_reached"})
            continue
        recipe = dict(RECIPES[name])
        out_dir = out_root / f"recipe_{name}"
        cfg = build_config(name, recipe, model, data, out_dir, max_seconds=max_seconds_each)
        t0 = time.monotonic()
        try:
            meta = trainer(cfg)
        except Exception as exc:
            meta = {"error": str(exc), "steps": 0, "elapsed_sec": 0.0, "hf_trained": False}
        train_elapsed = round(time.monotonic() - t0, 3)
        try:
            ev = evaluate(out_dir)
        except Exception as exc:
            ev = {"evaluated": False, "promotion": "rejected", "reasons": [f"eval_error: {exc}"],
                  "negative_flip_count": 0, "delta_pass": 0}
        base = ev.get("base") or {}
        adapter = ev.get("adapter") or {}
        results.append({
            "name": name,
            "recipe": recipe,
            "evaluated": bool(ev.get("evaluated")),
            "train": {k: meta.get(k) for k in (
                "steps", "elapsed_sec", "device", "hf_trained", "smoke",
                "stopped_reason", "lr", "r", "lora_dropout", "max_len",
                "kind_counts", "schedule_kind_counts", "masked_token_avg",
                "completion_token_avg", "losses", "error")},
            "train_wall_sec": train_elapsed,
            "eval": ev,
            "base_pass": base.get("pass"), "base_total": base.get("total"),
            "base_pass_rate": base.get("pass_rate"),
            "base_latency_ms": base.get("avg_latency_ms"),
            "adapter_pass": adapter.get("pass"), "adapter_total": adapter.get("total"),
            "adapter_pass_rate": adapter.get("pass_rate"),
            "adapter_latency_ms": adapter.get("avg_latency_ms"),
            "delta_pass": ev.get("delta_pass"),
            "negative_flip_count": ev.get("negative_flip_count"),
            "per_kind": ev.get("per_kind"),
            "promotion": ev.get("promotion"),
            "adapter_dir": str(out_dir),
        })
        if time.monotonic() - started >= max_total_seconds:
            for rest in names[names.index(name) + 1:]:
                results.append({"name": rest, "evaluated": False,
                                "skipped": "total_time_budget_reached"})
            break

    selection = select_best(results)
    elapsed_total = round(time.monotonic() - started, 3)
    report = {
        "schema": "p7d-recipe-search-v1",
        "data": str(data), "val": str(val), "model": model,
        "max_total_seconds": max_total_seconds,
        "max_seconds_each": max_seconds_each,
        "elapsed_total_sec": elapsed_total,
        "results": results,
        "selection": selection,
        "production_replaced": False,
    }
    (out_root / "recipe_search_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if ledger_path is not None:
        from auto_evolve.training import coevolve
        coevolve.append_decision(ledger_path, {
            "stage": "slow_recipe_search",
            "status": "candidate" if selection.get("promotion") == "candidate" else "rejected",
            "reason": "; ".join(selection.get("reasons") or []),
            "reasons": selection.get("reasons"),
            "selected": selection.get("selected"),
            "best_rejected": selection.get("best_rejected"),
            "recipes": [
                {"name": r.get("name"), "base_pass": r.get("base_pass"),
                 "base_total": r.get("base_total"), "adapter_pass": r.get("adapter_pass"),
                 "delta_pass": r.get("delta_pass"),
                 "negative_flip_count": r.get("negative_flip_count"),
                 "per_kind": r.get("per_kind"),
                 "train": {k: (r.get("train") or {}).get(k) for k in (
                     "steps", "elapsed_sec", "device", "hf_trained", "lr", "r", "lora_dropout")},
                 "skipped": r.get("skipped"), "evaluated": r.get("evaluated")}
                for r in results
            ],
            "production_replaced": False,
            "rollback": False,
            "note": "P7-D bounded real recipe search; candidates only, production untouched",
        })
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P7-D LoRA recipe search")
    ap.add_argument("--data", default=str(DEFAULT_DATA_DIR / "train.jsonl"))
    ap.add_argument("--val", default=str(DEFAULT_DATA_DIR / "val.jsonl"))
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out-root", default=str(DEFAULT_OUT_ROOT))
    ap.add_argument("--recipes", default="A,B,C")
    ap.add_argument("--max-total-seconds", type=float, default=600.0)
    ap.add_argument("--max-seconds-each", type=float, default=180.0)
    ap.add_argument("--max-new-tokens", type=int, default=64)
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    args = ap.parse_args(argv)
    names = [x.strip() for x in args.recipes.split(",") if x.strip()]
    report = run_recipe_search(
        Path(args.data), Path(args.val), args.model, Path(args.out_root), names,
        args.max_total_seconds, args.max_seconds_each, args.max_new_tokens,
        ledger_path=Path(args.ledger),
    )
    summary = {
        "elapsed_total_sec": report["elapsed_total_sec"],
        "selection": report["selection"],
        "results": [{k: r.get(k) for k in (
            "name", "evaluated", "skipped", "base_pass", "base_total",
            "adapter_pass", "delta_pass", "negative_flip_count", "per_kind")}
            for r in report["results"]],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
