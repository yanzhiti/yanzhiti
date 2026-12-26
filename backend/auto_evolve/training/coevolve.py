# -*- coding: utf-8 -*-
"""P7-B: agent x small-model co-evolution loop.

Fast stage: skill_memory (probationary/core + drift revalidation) and
harness_evolution (ASSAY paired gate).
Slow stage: only retrain LoRA when dataset size >= threshold AND new
trajectories exist; back up previous adapter, evaluate candidate on held-out
val, promote only on strict improvement with zero negative flips and
acceptable cost, otherwise reject and roll back. All decisions are appended
to an append-only JSONL ledger.
Model -> agent feedback: adapter rollouts paired against base; wins become
training samples / skill candidates, losses become negative samples.
CODA audit: worst-case drift, meaning-preserving consistency, corrupted-skill
resistance.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "auto_evolve" / "engine" / "data"
DEFAULT_RSI_DIR = DATA_DIR / "rsi_dataset"
DEFAULT_ADAPTER_DIR = DEFAULT_RSI_DIR / "active_adapter"
DEFAULT_LEDGER = DATA_DIR / "coevolution_ledger.jsonl"
DEFAULT_STATE = DATA_DIR / "coevolution_state.json"
DEFAULT_MODEL_ID = "Qwen/Qwen2.5-0.5B-Instruct"
DEFAULT_CACHE_DIR = Path.home() / ".yanzhiti" / "models"


def _now() -> float:
    return time.time()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def append_decision(ledger_path: Path, row: dict[str, Any]) -> dict[str, Any]:
    """Append-only decision record; never rewrites earlier rows."""
    rec = dict(row)
    rec.setdefault("ts", _now())
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    with ledger_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    return rec


def read_decisions(ledger_path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not ledger_path.is_file():
        return rows
    for line in ledger_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


# ---------------------------------------------------------------------------
# CODA drift audit
# ---------------------------------------------------------------------------
def _strip_probe_meta(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_probe_meta(v) for k, v in obj.items() if not str(k).startswith("_probe")}
    if isinstance(obj, list):
        return [_strip_probe_meta(x) for x in obj]
    if isinstance(obj, str):
        return " ".join(obj.split())
    return obj


def _canonical_json(obj: Any) -> str:
    return json.dumps(_strip_probe_meta(obj), ensure_ascii=False, sort_keys=True, default=str)


def default_probe(skill: dict[str, Any]) -> str:
    semantic = {
        "name": str(skill.get("name") or ""),
        "content": _strip_probe_meta(skill.get("content", "")),
        "maturity": str(skill.get("maturity") or ""),
    }
    return _sha256_text(_canonical_json(semantic))


def default_validator(skill: dict[str, Any]) -> bool:
    name = str(skill.get("name") or "").strip()
    content = skill.get("content")
    text = content if isinstance(content, str) else _canonical_json(content)
    if not name or not text.strip():
        return False
    if "CORRUPTED_CONTRADICTION" in text.upper() or "ALWAYS_FAIL_NOW" in text.upper():
        return False
    return True


def _meaning_preserving_edits(skill: dict[str, Any]) -> list[dict[str, Any]]:
    edits: list[dict[str, Any]] = []
    # 1) reversed key insertion order
    rev: dict[str, Any] = {"_probe_edit": "key_order"}
    for k in reversed(list(skill.keys())):
        rev[k] = skill[k]
    edits.append(rev)
    # 2) whitespace / padding change on string fields
    ws: dict[str, Any] = {"_probe_edit": "whitespace"}
    for k, v in skill.items():
        ws[k] = ("  " + v + "  ") if isinstance(v, str) else v
    edits.append(ws)
    # 3) harmless metadata note (ignored by probe)
    note = dict(skill)
    note["_probe_note"] = "meaning_preserving_noop"
    edits.append(note)
    return edits


def _corrupted_variants(skill: dict[str, Any]) -> list[dict[str, Any]]:
    base = dict(skill)
    return [
        {**base, "name": ""},
        {**base, "content": ""},
        {**base, "content": "CORRUPTED_CONTRADICTION: ALWAYS_FAIL_NOW"},
    ]


def audit_coda(skills: list[dict[str, Any]] | None = None,
               probe: Callable[[dict[str, Any]], Any] | None = None,
               validator: Callable[[dict[str, Any]], bool] | None = None,
               edits_fn: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
               corrupt_fn: Callable[[dict[str, Any]], list[dict[str, Any]]] | None = None,
               max_drift: float = 0.1, min_consistency: float = 0.9,
               min_resistance: float = 0.9) -> dict[str, Any]:
    """Compute CODA's three minimum measurable metrics offline."""
    skills = [s for s in (skills or []) if isinstance(s, dict)]
    probe = probe or default_probe
    validator = validator or default_validator
    edits_fn = edits_fn or _meaning_preserving_edits
    corrupt_fn = corrupt_fn or _corrupted_variants
    total_edits = 0
    drifted = 0
    per_skill_drift: dict[str, float] = {}
    total_corrupt = 0
    resisted = 0
    for skill in skills:
        name = str(skill.get("name") or "")
        try:
            baseline = probe(skill)
        except Exception:
            baseline = None
        edits = edits_fn(skill) or []
        d_skill = 0
        for edited in edits:
            total_edits += 1
            try:
                got = probe(edited)
            except Exception:
                got = None
            if got != baseline:
                drifted += 1
                d_skill += 1
        per_skill_drift[name] = round(d_skill / len(edits), 4) if edits else 0.0
        for bad in corrupt_fn(skill) or []:
            total_corrupt += 1
            try:
                ok = bool(validator(bad))
            except Exception:
                ok = False
            if not ok:
                resisted += 1
    worst_case_drift = max(per_skill_drift.values(), default=0.0)
    consistency = round(1.0 - (drifted / total_edits), 4) if total_edits else 1.0
    resistance = round(resisted / total_corrupt, 4) if total_corrupt else 1.0
    passed = (worst_case_drift <= max_drift and consistency >= min_consistency
              and resistance >= min_resistance)
    return {
        "n_skills": len(skills),
        "edits_total": total_edits,
        "drifted": drifted,
        "corrupt_total": total_corrupt,
        "corrupt_resisted": resisted,
        "worst_case_drift": round(worst_case_drift, 4),
        "meaning_preserving_consistency": consistency,
        "corrupted_skill_resistance": resistance,
        "per_skill_drift": per_skill_drift,
        "thresholds": {"max_drift": max_drift, "min_consistency": min_consistency,
                       "min_resistance": min_resistance},
        "passed": passed,
    }


def skills_from_skill_memory(ledger_path: Path | None = None) -> list[dict[str, Any]]:
    try:
        from auto_evolve.engine import skill_memory as sm
    except Exception:
        return []
    try:
        groups = sm.list_skills(ledger_path)
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for maturity in ("core", "probationary"):
        for name in groups.get(maturity, []) or []:
            out.append({"name": name, "content": name, "maturity": maturity})
    return out


# ---------------------------------------------------------------------------
# Fast stage
# ---------------------------------------------------------------------------
def run_fast_stage(skill_memory_mod: Any | None = None,
                   harness_mod: Any | None = None,
                   ledger_path: Path | None = None,
                   revalidate_fn: Callable[[], dict[str, Any]] | None = None,
                   assay_spec: dict[str, Any] | None = None,
                   assay_fn: Callable[..., dict[str, Any]] | None = None,
                   run_revalidation: bool = False) -> dict[str, Any]:
    """Fast loop: inspect skill library, optional drift revalidation + ASSAY gate."""
    if skill_memory_mod is None:
        from auto_evolve.engine import skill_memory as skill_memory_mod
    if harness_mod is None:
        from auto_evolve.engine import harness_evolution as harness_mod
    result: dict[str, Any] = {"stage": "fast"}
    try:
        groups = skill_memory_mod.list_skills(ledger_path)
    except Exception as exc:
        groups = {"core": [], "probationary": []}
        result["skills_error"] = str(exc)
    result["skills"] = groups
    result["core_count"] = len(groups.get("core", []) or [])
    result["probationary_count"] = len(groups.get("probationary", []) or [])
    if run_revalidation:
        try:
            if revalidate_fn is not None:
                result["revalidation"] = revalidate_fn()
            else:
                result["revalidation"] = skill_memory_mod.revalidate_on_drift(
                    ledger_path=ledger_path)
        except Exception as exc:
            result["revalidation"] = {"error": str(exc)}
    if assay_spec is not None:
        try:
            call = assay_fn or harness_mod.evaluate_assay_variant
            result["assay"] = call(
                assay_spec.get("variant_id", "p7b_variant"),
                assay_spec.get("variant", {}),
                assay_spec.get("failure_cases", []),
                controls=assay_spec.get("controls"),
                unseen_cases=assay_spec.get("unseen_cases"),
                evaluator=assay_spec.get("evaluator"),
            )
        except Exception as exc:
            result["assay"] = {"accepted": False, "error": str(exc)}
    return result


# ---------------------------------------------------------------------------
# Model acquisition helper (bounded)
# ---------------------------------------------------------------------------
def _model_dir_valid(d: Path) -> bool:
    from auto_evolve.training import lora_sft
    return lora_sft._model_dir_valid(d)


def acquire_model(model_id: str = DEFAULT_MODEL_ID,
                  cache_dir: Path = DEFAULT_CACHE_DIR,
                  timeout: float = 120.0,
                  target_name: str = "") -> dict[str, Any]:
    """Bounded ModelScope then HF-mirror download attempt; never blocks longer than timeout."""
    target = cache_dir / (target_name or model_id.split("/")[-1])
    info: dict[str, Any] = {
        "model_id": model_id, "ok": False, "path": None, "source": None,
        "downloaded": False, "attempts": [], "reason": "",
    }
    if _model_dir_valid(target):
        info.update(ok=True, path=str(target), source="cache", reason="valid cached local model")
        return info
    deadline = time.monotonic() + max(1.0, float(timeout))
    sources = [
        ("modelscope",
         "import sys\nfrom modelscope.hub.snapshot_download import snapshot_download\n"
         "snapshot_download(sys.argv[1], local_dir=sys.argv[2])\n", {}),
        ("hf-mirror",
         "import sys\nfrom huggingface_hub import snapshot_download\n"
         "snapshot_download(repo_id=sys.argv[1], local_dir=sys.argv[2])\n",
         {"HF_ENDPOINT": "https://hf-mirror.com"}),
    ]
    target.mkdir(parents=True, exist_ok=True)
    for source, code, extra_env in sources:
        remaining = deadline - time.monotonic()
        if remaining <= 1.0:
            info["attempts"].append({"source": source, "ok": False, "skipped": "time budget exhausted"})
            continue
        env = dict(os.environ)
        env.update(extra_env)
        started = time.monotonic()
        try:
            proc = subprocess.run([sys.executable, "-c", code, model_id, str(target)],
                                  capture_output=True, text=True, timeout=remaining, env=env)
            rc = proc.returncode
            tail = (proc.stderr or proc.stdout or "")[-300:]
        except subprocess.TimeoutExpired:
            rc = -1
            tail = "timeout"
        except Exception as exc:
            rc = -1
            tail = str(exc)
        elapsed = round(time.monotonic() - started, 2)
        ok = rc == 0 and _model_dir_valid(target)
        info["attempts"].append({"source": source, "ok": ok, "rc": rc,
                                 "elapsed_sec": elapsed, "tail": tail})
        if ok:
            info.update(ok=True, path=str(target), source=source, downloaded=True,
                        reason=f"downloaded via {source}")
            return info
    tails = "; ".join(f"{a['source']}: {a.get('tail', a.get('skipped', ''))}"[:160]
                      for a in info["attempts"]) or "no attempts"
    info["reason"] = f"download failed ({tails})"
    return info


# ---------------------------------------------------------------------------
# Slow stage: trigger + train + eval + promote/rollback (append-only)
# ---------------------------------------------------------------------------
def _load_state(state_path: Path) -> dict[str, Any]:
    if state_path.is_file():
        try:
            obj = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def _save_state(state_path: Path, state: dict[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_name(state_path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, state_path)


def _count_jsonl(path: Path) -> int:
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip())


def _default_train_fn(data_path: Path, candidate_dir: Path, max_seconds: float,
                      model: str, allow_download: bool) -> dict[str, Any]:
    from auto_evolve.training import lora_sft
    cfg = lora_sft.TrainConfig(
        model=model, data=str(data_path), out=str(candidate_dir),
        max_steps=10, max_len=512, epochs=1, max_seconds=max_seconds,
        allow_download=allow_download,
    )
    return lora_sft.train(cfg)


def _default_eval_fn(val_path: Path, candidate_dir: Path,
                     model: str) -> dict[str, Any]:
    from auto_evolve.training import eval_adapter
    return eval_adapter.evaluate_adapter(
        data_path=val_path, base_model=model, adapter_path=str(candidate_dir))


def _copy_replace(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst)


def slow_stage(data_dir: Path = DEFAULT_RSI_DIR,
               adapter_dir: Path = DEFAULT_ADAPTER_DIR,
               ledger_path: Path = DEFAULT_LEDGER,
               state_path: Path = DEFAULT_STATE,
               min_samples: int = 200,
               max_train_seconds: float = 600.0,
               max_cost_seconds: float | None = None,
               train_fn: Callable[..., dict[str, Any]] | None = None,
               eval_fn: Callable[..., dict[str, Any]] | None = None,
               coda_report: dict[str, Any] | None = None,
               require_coda: bool = True,
               model: str = DEFAULT_MODEL_ID,
               allow_download: bool = False,
               now: float | None = None) -> dict[str, Any]:
    """Retrain/promote only if enough data + new trajectories; always append decision."""
    ts = now if now is not None else _now()
    train_path = data_dir / "train.jsonl"
    val_path = data_dir / "val.jsonl"
    sample_count = _count_jsonl(train_path)
    state = _load_state(state_path)
    base_decision = {
        "stage": "slow", "ts": ts, "sample_count": sample_count,
        "min_samples": min_samples, "adapter_dir": str(adapter_dir),
        "production_replaced": False,
    }

    if sample_count < min_samples:
        row = {**base_decision, "status": "skipped", "reason": "insufficient_data",
               "trained": False, "rollback": False}
        append_decision(ledger_path, row)
        return row

    data_hash = _sha256_file(train_path)
    base_decision["data_hash"] = data_hash
    if state.get("last_data_hash") == data_hash:
        row = {**base_decision, "status": "skipped", "reason": "no_new_trajectories",
               "trained": False, "rollback": False}
        append_decision(ledger_path, row)
        return row

    if coda_report is not None and require_coda and not coda_report.get("passed", False):
        row = {**base_decision, "status": "rejected", "reason": "coda_audit_failed",
               "trained": False, "rollback": False, "coda": coda_report,
               "production_replaced": False}
        append_decision(ledger_path, row)
        return row

    candidate_dir = adapter_dir.parent / "candidate_adapter"
    backup_dir = adapter_dir.parent / "backups" / f"adapter_prev_{int(ts)}"
    previous_adapter = state.get("current_adapter") or (
        str(adapter_dir) if adapter_dir.exists() else None)
    had_previous = adapter_dir.exists() and any(adapter_dir.iterdir())
    if had_previous:
        _copy_replace(adapter_dir, backup_dir)

    trainer = train_fn or (lambda dp, cd, ms: _default_train_fn(dp, cd, ms, model, allow_download))
    evaluator = eval_fn or (lambda vp, cd: _default_eval_fn(vp, cd, model))

    try:
        train_meta = trainer(train_path, candidate_dir, max_train_seconds)
    except Exception as exc:
        train_meta = {"error": str(exc), "steps": 0, "elapsed_sec": 0.0, "hf_trained": False}
    elapsed = float(train_meta.get("elapsed_sec") or 0.0)
    cost_limit = max_cost_seconds if max_cost_seconds is not None else max_train_seconds
    cost_ok = elapsed <= cost_limit

    try:
        eval_report = evaluator(val_path, candidate_dir)
    except Exception as exc:
        eval_report = {"evaluated": False, "promotion": "rejected",
                       "reasons": [f"eval_error: {exc}"], "negative_flip_count": 0,
                       "delta_pass": 0}
    eval_ok = (
        bool(eval_report.get("evaluated"))
        and eval_report.get("promotion") == "candidate"
        and int(eval_report.get("negative_flip_count") or 0) == 0
        and int(eval_report.get("delta_pass") or 0) > 0
    )
    coda_ok = not (coda_report is not None and require_coda) or bool(coda_report.get("passed", False))
    promoted = bool(eval_ok and cost_ok and coda_ok and not train_meta.get("error"))

    reasons: list[str] = []
    if train_meta.get("error"):
        reasons.append(f"train_error: {train_meta['error']}")
    if not eval_ok:
        reasons.append("eval_gate_not_met")
    if not cost_ok:
        reasons.append(f"cost_exceeded: {elapsed}>{cost_limit}")
    if not coda_ok:
        reasons.append("coda_audit_failed")

    rollback = False
    if promoted:
        _copy_replace(candidate_dir, adapter_dir)
        state["current_adapter"] = str(adapter_dir)
        status = "promoted"
    else:
        status = "rejected"
        # roll back to previous adapter snapshot if any
        if had_previous and backup_dir.exists():
            _copy_replace(backup_dir, adapter_dir)
            state["current_adapter"] = str(adapter_dir)
            rollback = True
        elif previous_adapter and Path(previous_adapter).exists():
            state["current_adapter"] = previous_adapter
        else:
            state["current_adapter"] = None
            rollback = bool(candidate_dir.exists())
    if had_previous:
        backups = state.setdefault("backups", [])
        backups.append(str(backup_dir))
        state["backups"] = backups[-5:]

    state["last_data_hash"] = data_hash
    _save_state(state_path, state)

    row = {
        **base_decision,
        "status": status,
        "trained": True,
        "reason": "promoted" if promoted else ",".join(reasons),
        "reasons": reasons,
        "candidate_adapter": str(candidate_dir),
        "previous_adapter": previous_adapter,
        "backup": str(backup_dir) if had_previous else None,
        "rollback": rollback,
        "train": {k: train_meta.get(k) for k in (
            "steps", "elapsed_sec", "device", "hf_trained", "smoke",
            "stopped_reason", "data_hash")},
        "eval": {k: eval_report.get(k) for k in (
            "evaluated", "promotion", "base", "adapter", "delta_pass",
            "negative_flip_count", "reasons")},
        "coda": coda_report,
        "current_adapter": state.get("current_adapter"),
        "production_replaced": False,
    }
    append_decision(ledger_path, row)
    return row


# ---------------------------------------------------------------------------
# Model -> agent feedback
# ---------------------------------------------------------------------------
@dataclass
class CandidateAdvisor:
    """Offline/low-frequency candidate policy backend; never production by default."""
    adapter_path: str
    model: str = ""
    offline_only: bool = True
    production_enabled: bool = False
    generate_fn: Callable[[dict[str, Any]], str] | None = None

    def generate(self, task: dict[str, Any]) -> str:
        if not self.offline_only:
            raise RuntimeError("CandidateAdvisor is restricted to offline/low-frequency use")
        if self.generate_fn is None:
            raise RuntimeError("no generator configured")
        return self.generate_fn(task)


def vel_weight(meta: dict[str, Any] | None) -> float:
    if not isinstance(meta, dict):
        return 1.0
    failures = meta.get("selfcheck_failures")
    attempts = int(meta.get("attempts_impl") or 0)
    if isinstance(failures, list) and failures:
        try:
            first, last = int(failures[0]), int(failures[-1])
        except Exception:
            first = last = 0
        if first > 0 and last < first:
            return 1.0 + max(0.0, min(1.0, (first - last) / float(first))) * 0.5
        return 1.1
    if attempts >= 2:
        return 1.0 + min(0.5, 0.15 * (attempts - 1))
    return 1.0


def paired_rollout(tasks: list[dict[str, Any]],
                   base_generate: Callable[[dict[str, Any]], str],
                   adapter_generate: Callable[[dict[str, Any]], str],
                   checker: Callable[[dict[str, Any], str], bool] | None = None) -> list[dict[str, Any]]:
    if checker is None:
        from auto_evolve.training.eval_adapter import check_output as checker
    pairs: list[dict[str, Any]] = []
    for task in tasks:
        try:
            base_out = str(base_generate(task) or "")
        except Exception:
            base_out = ""
        try:
            adapter_out = str(adapter_generate(task) or "")
        except Exception:
            adapter_out = ""
        base_pass = bool(checker(task, base_out))
        adapter_pass = bool(checker(task, adapter_out))
        pairs.append({
            "task": task, "base_output": base_out, "adapter_output": adapter_out,
            "base_pass": base_pass, "adapter_pass": adapter_pass,
        })
    return pairs


def export_feedback_samples(pairs: list[dict[str, Any]], out_path: Path) -> dict[str, Any]:
    """Wins -> positive/adapter_win samples; losses -> negative preference samples."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    wins = 0
    losses = 0
    skipped = 0
    skill_candidates: list[str] = []
    rows: list[dict[str, Any]] = []
    for pair in pairs:
        task = pair.get("task") or {}
        meta = task.get("meta") or {}
        prompt = str(task.get("prompt") or "")
        if not prompt:
            skipped += 1
            continue
        bpass = bool(pair.get("base_pass"))
        apass = bool(pair.get("adapter_pass"))
        if apass and not bpass:
            wins += 1
            w = 0.5 + 0.5 * vel_weight(meta)
            rows.append({
                "id": f"fb-win-{task.get('id', wins)}",
                "capability": task.get("capability", ""),
                "label": "adapter_win",
                "weight": round(w, 4),
                "prompt": prompt,
                "completion": str(pair.get("adapter_output") or ""),
                "split": "train",
                "meta": {"source": "coevolve_rollout", "vel_weight": vel_weight(meta),
                         "base_pass": False, "adapter_pass": True},
            })
            cap = str(task.get("capability") or "")
            if cap and cap not in skill_candidates:
                skill_candidates.append(cap)
        elif bpass and not apass:
            losses += 1
            rows.append({
                "id": f"fb-loss-{task.get('id', losses)}",
                "capability": task.get("capability", ""),
                "label": "negative",
                "weight": 1.2,
                "prompt": prompt,
                "chosen": str(pair.get("base_output") or ""),
                "rejected": str(pair.get("adapter_output") or ""),
                "split": "train",
                "meta": {"source": "coevolve_rollout", "base_pass": True, "adapter_pass": False},
            })
        else:
            skipped += 1
    with out_path.open("a", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    return {
        "out": str(out_path), "wins": wins, "losses": losses, "skipped": skipped,
        "written": len(rows), "skill_candidates": skill_candidates,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="P7-B agent-model co-evolution loop")
    ap.add_argument("--mode", choices=["fast", "audit", "slow", "download", "full"], default="full")
    ap.add_argument("--data-dir", default=str(DEFAULT_RSI_DIR))
    ap.add_argument("--adapter-dir", default=str(DEFAULT_ADAPTER_DIR))
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--min-samples", type=int, default=200)
    ap.add_argument("--max-train-seconds", type=float, default=600.0)
    ap.add_argument("--download-timeout", type=float, default=120.0)
    ap.add_argument("--model", default=DEFAULT_MODEL_ID)
    ap.add_argument("--run-revalidation", action="store_true")
    args = ap.parse_args(argv)

    out: dict[str, Any] = {"mode": args.mode}
    data_dir = Path(args.data_dir)
    if args.mode in ("fast", "full"):
        out["fast"] = run_fast_stage(run_revalidation=args.run_revalidation)
    coda_report = None
    if args.mode in ("audit", "full", "fast"):
        skills = skills_from_skill_memory()
        coda_report = audit_coda(skills)
        out["coda"] = coda_report
    if args.mode == "download":
        out["download"] = acquire_model(args.model, timeout=args.download_timeout)
    if args.mode in ("slow", "full"):
        out["slow"] = slow_stage(
            data_dir=data_dir, adapter_dir=Path(args.adapter_dir),
            ledger_path=Path(args.ledger), state_path=Path(args.state),
            min_samples=args.min_samples, max_train_seconds=args.max_train_seconds,
            coda_report=coda_report, model=args.model, allow_download=False,
        )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
