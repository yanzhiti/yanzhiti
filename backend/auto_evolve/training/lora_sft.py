# -*- coding: utf-8 -*-
"""P7-A: bounded local HF LoRA SFT trainer for RSI datasets.

Supports Intel XPU (torch.xpu) with CPU fallback. Parameters are clamped to
safe small budgets (LoRA r=8, max_len<=1024, epochs<=2, bounded max_steps and
wall-clock max_seconds). If the base model is missing / a zero-byte
placeholder, a bounded download of Qwen2.5-0.5B-Instruct is attempted; on
failure a yanzhiti.llm_scratch GPT smoke run is recorded and explicitly marked
``hf_trained=false``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CACHE_DIR = Path.home() / ".yanzhiti" / "models"
FALLBACK_MODEL = "Qwen/Qwen2.5-0.5B-Instruct"
MAX_LEN_CAP = 1024
EPOCHS_CAP = 2
MAX_STEPS_CAP = 200
LORA_R = 8
ALLOWED_R = (4, 8)
KIND_SAMPLE_WEIGHTS = {
    "impl": 1.0, "contract_test": 1.0, "wiring": 0.5,
    "adapter_win": 0.8, "preference": 1.0, "progress": 1.0, "other": 1.0,
}


@dataclass
class TrainConfig:
    model: str
    data: str
    out: str
    r: int = LORA_R
    max_len: int = 1024
    epochs: int = 1
    max_steps: int = 20
    max_seconds: float = 600.0
    lr: float = 2e-4
    seed: int = 42
    allow_download: bool = True
    download_timeout: float = 180.0
    smoke_if_unavailable: bool = True
    batch_size: int = 1
    lora_alpha: int = 16
    lora_dropout: float = 0.05
    kind_balance: bool = True
    checkpoint_every: int = 0


def normalize_config(cfg: TrainConfig) -> tuple[TrainConfig, list[str]]:
    """Clamp hyper-parameters into bounded budgets; raise on invalid core args."""
    warnings: list[str] = []
    if not str(cfg.data or "").strip():
        raise ValueError("data path is required")
    if not str(cfg.out or "").strip():
        raise ValueError("out dir is required")
    if int(cfg.max_steps) < 1:
        raise ValueError("max_steps must be >= 1")
    if int(cfg.r) not in ALLOWED_R:
        warnings.append(f"LoRA r clamped from {cfg.r} to {LORA_R}")
        cfg.r = LORA_R
    try:
        lr = float(cfg.lr)
    except Exception:
        lr = 2e-4
    if not (0 < lr <= 1e-2):
        warnings.append(f"lr clamped from {cfg.lr} to 2e-5")
        lr = 2e-5
    cfg.lr = lr
    try:
        dp = float(cfg.lora_dropout)
    except Exception:
        dp = 0.05
    if dp < 0.0:
        dp = 0.0
    if dp > 0.5:
        warnings.append(f"lora_dropout clamped from {dp} to 0.5")
        dp = 0.5
    cfg.lora_dropout = dp
    if int(cfg.checkpoint_every) < 0:
        cfg.checkpoint_every = 0
    if cfg.max_len < 16:
        raise ValueError("max_len must be >= 16")
    if cfg.max_len > MAX_LEN_CAP:
        warnings.append(f"max_len clamped from {cfg.max_len} to {MAX_LEN_CAP}")
        cfg.max_len = MAX_LEN_CAP
    e = max(1, int(cfg.epochs))
    if e > EPOCHS_CAP:
        warnings.append(f"epochs clamped from {e} to {EPOCHS_CAP}")
        e = EPOCHS_CAP
    cfg.epochs = e
    if cfg.max_steps > MAX_STEPS_CAP:
        warnings.append(f"max_steps clamped from {cfg.max_steps} to {MAX_STEPS_CAP}")
        cfg.max_steps = MAX_STEPS_CAP
    if cfg.max_seconds <= 0:
        cfg.max_seconds = 60.0
        warnings.append("max_seconds reset to 60")
    if cfg.batch_size < 1:
        cfg.batch_size = 1
    return cfg, warnings


def effective_steps(n_examples: int, cfg: TrainConfig) -> int:
    if n_examples <= 0:
        return 0
    planned = n_examples * cfg.epochs
    return max(1, min(int(cfg.max_steps), planned))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_examples(data_path: Path) -> list[dict[str, Any]]:
    if not data_path.exists():
        raise FileNotFoundError(str(data_path))
    out: list[dict[str, Any]] = []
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
            completion = rec.get("completion")
            if rec.get("label") == "preference" or completion is None:
                completion = rec.get("chosen") or ""
            completion = str(completion or "")
            if not prompt.strip() or not completion.strip():
                continue
            meta = rec.get("meta") if isinstance(rec.get("meta"), dict) else {}
            label = rec.get("label", "")
            kind = str(meta.get("sample_kind") or "")
            if not kind:
                if label == "preference":
                    kind = "negative" if meta.get("sample_kind") == "negative" else "preference"
                elif label == "progress":
                    kind = "progress"
                elif label == "adapter_win":
                    kind = "adapter_win"
                elif label == "positive":
                    kind = "impl"
                else:
                    kind = str(label or "other")
            out.append({
                "id": rec.get("id", ""),
                "prompt": prompt,
                "completion": completion,
                "weight": float(rec.get("weight") or 1.0),
                "label": label,
                "kind": kind,
            })
    return out


def build_token_labels(prompt_ids: list[int], completion_ids: list[int]) -> tuple[list[int], list[int]]:
    """Mask prompt tokens with -100 so loss is computed on completion only."""
    input_ids = list(prompt_ids) + list(completion_ids)
    labels = [-100] * len(prompt_ids) + list(completion_ids)
    return input_ids, labels


def build_aligned_example(tokenizer: Any, prompt: str, completion: str,
                          max_len: int, min_completion_tokens: int = 32) -> tuple[list[int], list[int]]:
    """Tokenize prompt+completion, truncating prompt first so completion isn't fully cut."""
    prompt_text = f"### Instruction:\n{prompt}\n### Response:\n"
    eos = tokenizer.eos_token or ""
    p_ids = tokenizer(prompt_text, add_special_tokens=False)["input_ids"]
    c_ids = tokenizer(completion + eos, add_special_tokens=False)["input_ids"]
    if not c_ids:
        c_ids = [tokenizer.eos_token_id or 0]
    reserve = min(max(1, min_completion_tokens), max_len - 1)
    max_prompt = max(0, max_len - reserve)
    if len(p_ids) > max_prompt:
        p_ids = p_ids[:max_prompt]
    remain = max(1, max_len - len(p_ids))
    c_ids = c_ids[:remain]
    return build_token_labels(p_ids, c_ids)


def build_step_schedule(examples: list[dict[str, Any]], steps: int,
                        kind_balance: bool = True, seed: int = 42,
                        kind_weights: dict[str, float] | None = None) -> list[int]:
    """Deterministic index schedule with optional per-kind sampling weights."""
    if not examples or steps <= 0:
        return []
    weights_map = dict(KIND_SAMPLE_WEIGHTS)
    if kind_weights:
        weights_map.update(kind_weights)
    import random
    rng = random.Random(seed)
    if not kind_balance:
        return [i % len(examples) for i in range(steps)]
    # weight each example by kind weight / kind frequency so small kinds are not starved
    kind_counts: dict[str, int] = {}
    for ex in examples:
        k = str(ex.get("kind") or "other")
        kind_counts[k] = kind_counts.get(k, 0) + 1
    weights: list[float] = []
    for ex in examples:
        k = str(ex.get("kind") or "other")
        w = max(0.05, float(weights_map.get(k, 1.0)))
        # normalize by kind size then weight: wiring gets lower per-kind share
        weights.append(w / max(1, kind_counts.get(k, 1)))
    return rng.choices(range(len(examples)), weights=weights, k=steps)


def _model_dir_valid(d: Path) -> bool:
    if not d.exists() or not d.is_dir():
        return False
    if not (d / "config.json").exists():
        return False
    weights = list(d.glob("*.safetensors")) + list(d.glob("pytorch_model*.bin")) + list(d.glob("model*.pt"))
    if not weights:
        return False
    return any(p.stat().st_size > 1024 for p in weights)


def resolve_model(model: str, cache_dir: Path = DEFAULT_CACHE_DIR,
                  allow_download: bool = True,
                  download_timeout: float = 180.0) -> dict[str, Any]:
    """Check model availability; bounded download fallback to Qwen2.5-0.5B-Instruct."""
    info: dict[str, Any] = {
        "requested": model,
        "ok": False,
        "path": None,
        "source": None,
        "placeholder_detected": False,
        "downloaded": False,
        "reason": "",
    }
    p = Path(model)
    looks_local = p.is_absolute() or model.startswith(".") or ("/" in model and not model.startswith("Qwen/") and (p.suffix == "" or p.exists()))
    if p.exists() and p.is_dir():
        if _model_dir_valid(p):
            info.update(ok=True, path=str(p), source="local_dir", reason="valid local model dir")
            return info
        weights = list(p.glob("*.safetensors")) + list(p.glob("pytorch_model*.bin"))
        if any(w.stat().st_size == 0 for w in weights):
            info["placeholder_detected"] = True
            info["reason"] = "local model is a zero-byte placeholder"
        else:
            info["reason"] = "local model dir has no usable weights"
    elif looks_local and not p.exists():
        info["reason"] = "local model path does not exist"

    target = cache_dir / "Qwen2.5-0.5B-Instruct"
    if _model_dir_valid(target):
        info.update(ok=True, path=str(target), source="cache", reason="cached fallback model")
        return info
    if not allow_download:
        info["reason"] = (info["reason"] + "; download disabled").strip("; ")
        return info

    target.mkdir(parents=True, exist_ok=True)
    code = (
        "import sys\n"
        "from huggingface_hub import snapshot_download\n"
        "snapshot_download(repo_id=sys.argv[1], local_dir=sys.argv[2])\n"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code, FALLBACK_MODEL, str(target)],
            capture_output=True, text=True, timeout=download_timeout,
        )
    except subprocess.TimeoutExpired:
        info["reason"] = (info["reason"] + f"; download timed out after {download_timeout}s").strip("; ")
        return info
    except Exception as exc:  # pragma: no cover - environment dependent
        info["reason"] = (info["reason"] + f"; download error: {exc}").strip("; ")
        return info
    if proc.returncode != 0 or not _model_dir_valid(target):
        tail = (proc.stderr or proc.stdout or "")[-300:]
        info["reason"] = (info["reason"] + f"; download failed rc={proc.returncode}: {tail}").strip("; ")
        return info
    info.update(ok=True, path=str(target), source="downloaded", downloaded=True,
                reason="downloaded Qwen2.5-0.5B-Instruct")
    return info


def _pick_device(torch_mod: Any) -> str:
    try:
        if hasattr(torch_mod, "xpu") and torch_mod.xpu.is_available():
            return "xpu"
    except Exception:
        pass
    return "cpu"


def _train_hf(cfg: TrainConfig, examples: list[dict[str, Any]], model_path: str,
              steps: int, started: float, warnings: list[str]) -> dict[str, Any]:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    device = _pick_device(torch)
    torch.manual_seed(cfg.seed)
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token
    dtype = torch.float16 if device == "xpu" else torch.float32
    model = AutoModelForCausalLM.from_pretrained(
        model_path, local_files_only=True, dtype=dtype,
    )
    model.to(device)
    lora_cfg = LoraConfig(
        r=cfg.r, lora_alpha=cfg.lora_alpha, lora_dropout=cfg.lora_dropout,
        bias="none", task_type="CAUSAL_LM",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj"],
    )
    model = get_peft_model(model, lora_cfg)
    model.train()

    aligned: list[tuple[list[int], list[int], str]] = []
    for ex in examples:
        ids, labels = build_aligned_example(tokenizer, ex["prompt"], ex["completion"], cfg.max_len)
        aligned.append((ids, labels, str(ex.get("kind") or "other")))
    if not aligned:
        raise ValueError("no aligned training examples after tokenization")
    schedule = build_step_schedule(examples, steps, cfg.kind_balance, cfg.seed)
    kind_counts: dict[str, int] = {}
    schedule_kind_counts: dict[str, int] = {}
    for _ids, _labels, k in aligned:
        kind_counts[k] = kind_counts.get(k, 0) + 1
    for idx in schedule:
        k = aligned[idx][2]
        schedule_kind_counts[k] = schedule_kind_counts.get(k, 0) + 1
    masked_avg = round(sum(sum(1 for x in labels if x == -100) for _i, labels, _k in aligned) / len(aligned), 1)
    completion_avg = round(sum(sum(1 for x in labels if x != -100) for _i, labels, _k in aligned) / len(aligned), 1)

    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=cfg.lr)
    losses: list[dict[str, Any]] = []
    step = 0
    deadline = started + cfg.max_seconds
    stopped_reason = "max_steps_reached"
    out_dir = Path(cfg.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoints: list[str] = []
    while step < steps:
        if time.monotonic() >= deadline:
            stopped_reason = "time_budget_reached"
            break
        idx = schedule[step]
        ids_l, labels_l, _kind = aligned[idx]
        ids = torch.tensor([ids_l], dtype=torch.long, device=device)
        labels = torch.tensor([labels_l], dtype=torch.long, device=device)
        out = model(input_ids=ids, labels=labels)
        loss = out.loss
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        step += 1
        losses.append({"step": step, "loss": round(float(loss.detach().cpu()), 6)})
        if cfg.checkpoint_every > 0 and step % cfg.checkpoint_every == 0 and step < steps:
            ck = out_dir / f"checkpoint_step_{step}"
            model.save_pretrained(str(ck))
            checkpoints.append(str(ck))
        if time.monotonic() >= deadline:
            stopped_reason = "time_budget_reached"
            break

    model.save_pretrained(str(out_dir))
    peak_mem = None
    try:
        if device == "xpu":
            peak_mem = int(torch.xpu.max_memory_allocated() / (1024 * 1024))
    except Exception:
        peak_mem = None
    try:
        import gc
        del model, optimizer
        gc.collect()
        if device == "xpu":
            torch.xpu.empty_cache()
    except Exception:
        pass
    return {
        "steps": step, "losses": losses, "device": device,
        "val_loss": None, "stopped_reason": stopped_reason,
        "peak_mem_mb": peak_mem, "warnings": warnings,
        "kind_counts": kind_counts, "schedule_kind_counts": schedule_kind_counts,
        "masked_token_avg": masked_avg, "completion_token_avg": completion_avg,
        "checkpoints": checkpoints, "loss_only_completion": True,
    }


def _smoke_scratch(cfg: TrainConfig, examples: list[dict[str, Any]],
                   steps: int, started: float) -> dict[str, Any]:
    """Small from-scratch GPT smoke using yanzhiti.llm_scratch (not HF training)."""
    src = ROOT / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    import torch
    from yanzhiti.llm_scratch._gpt import GPTConfig, GPTModel
    from yanzhiti.llm_scratch._tokenizer import BPETokenizer

    device = "cpu"
    torch.manual_seed(cfg.seed)
    tok = BPETokenizer.from_yanzhiti_tokenizer()
    texts = [f"{ex['prompt']}\n{ex['completion']}" for ex in examples]
    seqs: list[list[int]] = []
    for t in texts:
        ids = tok.encode(t)[: max(8, cfg.max_len)]
        if len(ids) < 8:
            ids = ids + [0] * (8 - len(ids))
        seqs.append(ids)
    vocab = max(max((max(s) for s in seqs), default=0) + 1, 64)
    gpt_cfg = GPTConfig(vocab_size=vocab, context_length=max(len(s) for s in seqs),
                        emb_dim=32, n_heads=2, n_layers=1, drop_rate=0.0)
    model = GPTModel(gpt_cfg).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    losses: list[dict[str, Any]] = []
    step = 0
    deadline = started + min(cfg.max_seconds, 120.0)
    stopped_reason = "max_steps_reached"
    while step < steps:
        if time.monotonic() >= deadline:
            stopped_reason = "time_budget_reached"
            break
        ids = seqs[step % len(seqs)]
        x = torch.tensor([ids[:-1]], dtype=torch.long, device=device)
        y = torch.tensor([ids[1:]], dtype=torch.long, device=device)
        logits, _ = model(x)
        loss = torch.nn.functional.cross_entropy(
            logits.reshape(-1, logits.size(-1)), y.reshape(-1))
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        step += 1
        losses.append({"step": step, "loss": round(float(loss.detach().cpu()), 6)})
        if time.monotonic() >= deadline:
            stopped_reason = "time_budget_reached"
            break
    out_dir = Path(cfg.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    ckpt = out_dir / "scratch_smoke.pt"
    torch.save({"model_state": model.state_dict(), "config": asdict(gpt_cfg)}, ckpt)
    return {
        "steps": step, "losses": losses, "device": device,
        "val_loss": None, "stopped_reason": stopped_reason,
        "peak_mem_mb": None, "checkpoint": str(ckpt),
    }


TrainerFactory = Callable[..., dict[str, Any]]


def train(cfg: TrainConfig, trainer_factory: TrainerFactory | None = None,
          cache_dir: Path = DEFAULT_CACHE_DIR,
          model_resolver: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    cfg, warnings = normalize_config(cfg)
    started = time.monotonic()
    data_path = Path(cfg.data)
    examples = load_examples(data_path)
    data_hash = sha256_file(data_path)
    out_dir = Path(cfg.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    steps = effective_steps(len(examples), cfg)

    if trainer_factory is not None:
        res = trainer_factory(examples=examples, config=cfg, steps=steps)
        model_info = {"ok": True, "path": cfg.model, "source": "injected", "reason": "injected trainer",
                      "placeholder_detected": False, "downloaded": False}
        hf_trained = True
        smoke = False
        device = res.get("device", "fake")
        losses = res.get("losses", [])
        actual_steps = int(res.get("steps", steps))
        stopped = res.get("stopped_reason", "max_steps_reached")
    else:
        resolver = model_resolver or resolve_model
        model_info = resolver(cfg.model, cache_dir=cache_dir,
                              allow_download=cfg.allow_download,
                              download_timeout=cfg.download_timeout)
        if model_info.get("ok"):
            res = _train_hf(cfg, examples, str(model_info["path"]), steps, started, warnings)
            hf_trained = True
            smoke = False
        elif cfg.smoke_if_unavailable:
            try:
                res = _smoke_scratch(cfg, examples, min(steps, 10), started)
                res["warnings"] = warnings + ["base model unavailable; HF LoRA training NOT completed",
                                              f"model_reason: {model_info.get('reason')}"]
                hf_trained = False
                smoke = True
            except Exception as exc:
                elapsed = time.monotonic() - started
                res = {"steps": 0, "losses": [], "device": "none", "val_loss": None,
                       "stopped_reason": f"smoke_failed: {exc}", "peak_mem_mb": None,
                       "warnings": warnings}
                hf_trained = False
                smoke = False
        else:
            elapsed = time.monotonic() - started
            res = {"steps": 0, "losses": [], "device": "none", "val_loss": None,
                   "stopped_reason": f"model_unavailable: {model_info.get('reason')}",
                   "peak_mem_mb": None, "warnings": warnings}
            hf_trained = False
            smoke = False
        device = res.get("device", "cpu")
        losses = res.get("losses", [])
        actual_steps = int(res.get("steps", 0))
        stopped = res.get("stopped_reason", "")

    elapsed = round(time.monotonic() - started, 3)
    meta = {
        "schema": "p7a-lora-meta-v1",
        "model": cfg.model,
        "model_resolution": model_info,
        "data_path": str(data_path.name),
        "data_hash": data_hash,
        "n_examples": len(examples),
        "r": cfg.r,
        "max_len": cfg.max_len,
        "epochs": cfg.epochs,
        "requested_max_steps": cfg.max_steps,
        "max_seconds": cfg.max_seconds,
        "lr": cfg.lr,
        "lora_alpha": cfg.lora_alpha,
        "lora_dropout": cfg.lora_dropout,
        "kind_balance": cfg.kind_balance,
        "checkpoint_every": cfg.checkpoint_every,
        "steps": actual_steps,
        "elapsed_sec": elapsed,
        "device": device,
        "losses": losses,
        "val_loss": res.get("val_loss"),
        "stopped_reason": stopped,
        "hf_trained": hf_trained,
        "smoke": smoke,
        "peak_mem_mb": res.get("peak_mem_mb"),
        "adapter_dir": str(out_dir),
        "warnings": list(dict.fromkeys(res.get("warnings", warnings))),
        "kind_counts": res.get("kind_counts"),
        "schedule_kind_counts": res.get("schedule_kind_counts"),
        "masked_token_avg": res.get("masked_token_avg"),
        "completion_token_avg": res.get("completion_token_avg"),
        "checkpoints": res.get("checkpoints", []),
        "loss_only_completion": res.get("loss_only_completion", True),
    }
    if res.get("checkpoint"):
        meta["checkpoint"] = res["checkpoint"]
    (out_dir / "loss.json").write_text(json.dumps(losses, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bounded local HF LoRA SFT trainer")
    ap.add_argument("--model", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--r", type=int, default=LORA_R)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--dropout", type=float, default=0.05)
    ap.add_argument("--no-kind-balance", action="store_true")
    ap.add_argument("--checkpoint-every", type=int, default=0)
    ap.add_argument("--max-len", type=int, default=1024)
    ap.add_argument("--epochs", type=int, default=1)
    ap.add_argument("--max-steps", type=int, default=20)
    ap.add_argument("--max-seconds", type=float, default=600.0)
    ap.add_argument("--download-timeout", type=float, default=180.0)
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--no-smoke", action="store_true")
    args = ap.parse_args(argv)
    cfg = TrainConfig(
        model=args.model, data=args.data, out=args.out, r=args.r,
        max_len=args.max_len, epochs=args.epochs, max_steps=args.max_steps,
        max_seconds=args.max_seconds, download_timeout=args.download_timeout,
        allow_download=not args.no_download, smoke_if_unavailable=not args.no_smoke,
        lr=args.lr, lora_dropout=args.dropout, kind_balance=not args.no_kind_balance,
        checkpoint_every=args.checkpoint_every,
    )
    meta = train(cfg)
    print(json.dumps({k: meta.get(k) for k in (
        "model", "steps", "elapsed_sec", "device", "hf_trained", "smoke",
        "stopped_reason", "warnings", "r", "lr", "lora_dropout",
        "kind_counts", "schedule_kind_counts", "masked_token_avg",
        "completion_token_avg")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
