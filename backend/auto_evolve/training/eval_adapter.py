# -*- coding: utf-8 -*-
"""P7-A: held-out adapter evaluation and promotion gate.

Compares base vs base+adapter on held-out samples (pass, negative_flip,
latency). Only marks ``candidate`` when the adapter strictly improves and has
zero regressions. Never replaces the production model in this wave.
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = ROOT / "auto_evolve" / "engine" / "data" / "rsi_dataset" / "val.jsonl"


def load_tasks(data_path: Path) -> list[dict[str, Any]]:
    tasks: list[dict[str, Any]] = []
    if not data_path.exists():
        return tasks
    with data_path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            prompt = str(rec.get("prompt") or "")
            reference = str(rec.get("completion") or rec.get("chosen") or "")
            if not prompt.strip() or not reference.strip():
                continue
            checks = rec.get("checks") if isinstance(rec.get("checks"), dict) else None
            if checks is None:
                must = ["def run"] if "def run" in reference else ["def "]
                checks = {
                    "must_contain": must,
                    "forbidden": ["raise NotImplementedError"],
                    "min_len": min(40, max(8, len(reference) // 4)),
                }
            meta = rec.get("meta") or {}
            kind = str(meta.get("sample_kind") or "")
            if not kind:
                label = rec.get("label") or ""
                kind = "preference" if label == "preference" else ("progress" if label == "progress" else "impl")
            tasks.append({
                "id": rec.get("id") or f"task-{len(tasks)}",
                "capability": rec.get("capability") or "",
                "kind": kind,
                "prompt": prompt,
                "reference": reference,
                "checks": checks,
                "meta": meta,
            })
    return tasks


def check_output(task: dict[str, Any], output: str) -> bool:
    text = output or ""
    checks = task.get("checks") or {}
    if len(text.strip()) < int(checks.get("min_len", 1)):
        return False
    for token in checks.get("must_contain") or []:
        if token and token not in text:
            return False
    for token in checks.get("forbidden") or []:
        if token and token in text:
            return False
    return True


Generator = Callable[[dict[str, Any]], str]


def _score(tasks: list[dict[str, Any]], generator: Generator) -> dict[str, Any]:
    passed = 0
    latencies: list[float] = []
    details: list[dict[str, Any]] = []
    for t in tasks:
        start = time.perf_counter()
        try:
            out = generator(t)
            ok = check_output(t, str(out or ""))
            err = ""
        except Exception as exc:  # pragma: no cover - defensive
            out = ""
            ok = False
            err = str(exc)
        ms = round((time.perf_counter() - start) * 1000.0, 3)
        latencies.append(ms)
        passed += 1 if ok else 0
        details.append({"id": t["id"], "capability": t["capability"],
                        "kind": t.get("kind", "unknown"), "pass": ok,
                        "latency_ms": ms, "error": err})
    total = len(tasks)
    per_kind: dict[str, dict[str, Any]] = {}
    for d in details:
        k = str(d.get("kind") or "unknown")
        bucket = per_kind.setdefault(k, {"total": 0, "pass": 0})
        bucket["total"] += 1
        bucket["pass"] += 1 if d["pass"] else 0
    for bucket in per_kind.values():
        bucket["pass_rate"] = round(bucket["pass"] / bucket["total"], 4) if bucket["total"] else 0.0
    return {
        "total": total,
        "pass": passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "avg_latency_ms": round(sum(latencies) / total, 3) if total else 0.0,
        "per_kind": per_kind,
        "details": details,
    }


def evaluate_pair(tasks: list[dict[str, Any]], base_gen: Generator,
                  adapter_gen: Generator) -> dict[str, Any]:
    if not tasks:
        return {
            "evaluated": False,
            "promotion": "rejected",
            "reasons": ["no held-out tasks available"],
            "production_replaced": False,
        }
    base = _score(tasks, base_gen)
    adapter = _score(tasks, adapter_gen)
    base_by_id = {d["id"]: d for d in base["details"]}
    adapter_by_id = {d["id"]: d for d in adapter["details"]}
    negative_flips: list[str] = []
    improved: list[str] = []
    regressed: list[str] = []
    for tid, b in base_by_id.items():
        a = adapter_by_id.get(tid)
        if a is None:
            continue
        if b["pass"] and not a["pass"]:
            negative_flips.append(tid)
            regressed.append(tid)
        elif not b["pass"] and a["pass"]:
            improved.append(tid)
    reasons: list[str] = []
    if adapter["pass"] > base["pass"]:
        reasons.append(f"pass improved {base['pass']}->{adapter['pass']}")
    elif adapter["pass"] < base["pass"]:
        reasons.append(f"pass regressed {base['pass']}->{adapter['pass']}")
    else:
        reasons.append(f"no pass improvement ({base['pass']}=={adapter['pass']})")
    if negative_flips:
        reasons.append(f"negative_flips={len(negative_flips)}")
    is_candidate = (
        adapter["pass"] > base["pass"]
        and len(negative_flips) == 0
        and len(regressed) == 0
    )
    per_kind_report: dict[str, dict[str, Any]] = {}
    for kind in sorted(set(base["per_kind"]) | set(adapter["per_kind"])):
        b = base["per_kind"].get(kind, {"total": 0, "pass": 0})
        a = adapter["per_kind"].get(kind, {"total": 0, "pass": 0})
        per_kind_report[kind] = {
            "total": b.get("total", a.get("total", 0)),
            "base_pass": b.get("pass", 0),
            "adapter_pass": a.get("pass", 0),
            "delta_pass": a.get("pass", 0) - b.get("pass", 0),
            "negative_flips": sum(
                1 for tid in negative_flips
                if str(base_by_id.get(tid, {}).get("kind") or "") == kind),
        }
    return {
        "evaluated": True,
        "base": {k: base[k] for k in ("total", "pass", "pass_rate", "avg_latency_ms")},
        "adapter": {k: adapter[k] for k in ("total", "pass", "pass_rate", "avg_latency_ms")},
        "per_kind": per_kind_report,
        "base_per_kind": base["per_kind"],
        "adapter_per_kind": adapter["per_kind"],
        "improved": improved,
        "regressed": regressed,
        "negative_flip_count": len(negative_flips),
        "negative_flips": negative_flips,
        "delta_pass": adapter["pass"] - base["pass"],
        "promotion": "candidate" if is_candidate else "rejected",
        "reasons": reasons,
        "production_replaced": False,
        "note": "candidate only; production model is never auto-replaced in P7-A",
    }


def _hf_generator(model_path: str, adapter_path: str | None, max_new_tokens: int = 96) -> Generator:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = "xpu" if (hasattr(torch, "xpu") and torch.xpu.is_available()) else "cpu"
    tok = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    dtype = torch.float16 if device == "xpu" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(model_path, local_files_only=True, dtype=dtype)
    if adapter_path:
        from peft import PeftModel
        model = PeftModel.from_pretrained(model, adapter_path)
    model.to(device)
    model.eval()

    def gen(task: dict[str, Any]) -> str:
        prompt = f"### Instruction:\n{task['prompt']}\n### Response:\n"
        inputs = tok(prompt, return_tensors="pt", truncation=True, max_length=512).to(device)
        with torch.no_grad():
            out = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        text = tok.decode(out[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True)
        return text

    return gen


def _answers_generator(answers: dict[str, str]) -> Generator:
    return lambda task: str(answers.get(task["id"], ""))


def evaluate_adapter(data_path: Path = DEFAULT_DATA,
                     base_answers: dict[str, str] | None = None,
                     adapter_answers: dict[str, str] | None = None,
                     base_model: str | None = None,
                     adapter_path: str | None = None,
                     max_new_tokens: int = 96) -> dict[str, Any]:
    tasks = load_tasks(data_path)
    if base_answers is not None and adapter_answers is not None:
        report = evaluate_pair(tasks, _answers_generator(base_answers),
                               _answers_generator(adapter_answers))
        report["mode"] = "answers"
        report["data"] = data_path.name
        return report
    if base_model and adapter_path:
        from auto_evolve.training import lora_sft
        info = lora_sft.resolve_model(base_model, allow_download=False)
        if not info.get("ok"):
            return {"evaluated": False, "promotion": "rejected",
                    "reasons": [f"base model unavailable: {info.get('reason')}"],
                    "production_replaced": False, "mode": "hf"}
        if not Path(adapter_path).exists():
            return {"evaluated": False, "promotion": "rejected",
                    "reasons": [f"adapter path missing: {adapter_path}"],
                    "production_replaced": False, "mode": "hf"}
        try:
            base_gen = _hf_generator(model_path := str(info["path"]), None, max_new_tokens)
            adapter_gen = _hf_generator(model_path, adapter_path, max_new_tokens)
            report = evaluate_pair(tasks, base_gen, adapter_gen)
            report["mode"] = "hf"
            report["data"] = data_path.name
            return report
        except Exception as exc:
            return {"evaluated": False, "promotion": "rejected",
                    "reasons": [f"hf evaluation failed: {exc}"],
                    "production_replaced": False, "mode": "hf"}
    return {"evaluated": False, "promotion": "rejected",
            "reasons": ["no evaluation inputs provided"], "production_replaced": False,
            "mode": "none"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Held-out adapter promotion gate")
    ap.add_argument("--data", default=str(DEFAULT_DATA))
    ap.add_argument("--base-model", default="")
    ap.add_argument("--adapter", default="")
    ap.add_argument("--base-answers", default="")
    ap.add_argument("--adapter-answers", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--max-new-tokens", type=int, default=96)
    args = ap.parse_args(argv)
    ba = json.loads(Path(args.base_answers).read_text(encoding="utf-8")) if args.base_answers else None
    aa = json.loads(Path(args.adapter_answers).read_text(encoding="utf-8")) if args.adapter_answers else None
    report = evaluate_adapter(Path(args.data), ba, aa, args.base_model or None,
                              args.adapter or None, args.max_new_tokens)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "details"}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
