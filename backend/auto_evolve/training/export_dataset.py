# -*- coding: utf-8 -*-
"""P7-A: export RSI trajectory SFT / preference / progress dataset.

Reads the append-only feature foundry ledger plus generated feature
implementations / contract tests, sanitizes secrets and absolute paths,
deduplicates, groups by capability and time-splits train/val without leakage,
and writes dataset JSONL + manifest JSON.

Never fabricates samples: if too few adopted features exist, the manifest
reports ``insufficient: true`` and the actual counts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER = ROOT / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
DEFAULT_FEATURE_DIR = ROOT / "auto_evolve" / "engine" / "features"
DEFAULT_OUT_DIR = ROOT / "auto_evolve" / "engine" / "data" / "rsi_dataset"
DEFAULT_FEEDBACK_PATH = DEFAULT_OUT_DIR / "feedback.jsonl"
DEFAULT_ROLLOUT_PATH = DEFAULT_OUT_DIR / "rollout_pairs.jsonl"
TEST_ASSET_DIRS = (
    ROOT / "tests" / "unit" / "evolved_features",
    ROOT / "tests" / "unit" / "auto_evolve" / "evolved_features",
)
CONSUMER_FILES = (
    "core/analyzer.py",
    "core/processor.py",
    "dual_model_gateway/experience_router.py",
    "dual_model_gateway/gateway.py",
    "dual_model_gateway/kv_cache_compressor.py",
)
_CALL_RE = re.compile(r'feature_registry\.call\(\s*["\']([A-Za-z0-9_]+)["\']')
SCHEMA_VERSION = "p7a-rsi-dataset-v2"
MIN_ADOPTED_FOR_READY = 5

_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)(api[_-]?key|ark[_-]?api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_\-\.]{8,}['\"]?"),
    re.compile(r"(?i)Bearer\s+[A-Za-z0-9_\-\.]{8,}"),
    re.compile(r"(?i)(?:^|[\s'\"])[A-Za-z0-9]{32,}(?:[\s'\"]|$)"),
]
_ABS_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\(?:[^\s'\"<>|]+\\?)+"),
    re.compile(r"/(?:home|Users|root|mnt|data)/[^\s'\"<>]+"),
]
_EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def sanitize_text(text: Any) -> str:
    """Remove secrets, credentials, e-mails and absolute host paths."""
    if text is None:
        return ""
    s = str(text)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("<REDACTED_SECRET>", s)
    for pat in _ABS_PATH_PATTERNS:
        s = pat.sub("<ABS_PATH>", s)
    s = _EMAIL_PATTERN.sub("<REDACTED_EMAIL>", s)
    return s


def sanitize_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return sanitize_text(obj)
    if isinstance(obj, list):
        return [sanitize_obj(x) for x in obj]
    if isinstance(obj, dict):
        return {sanitize_text(k): sanitize_obj(v) for k, v in obj.items()}
    return obj


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_ledger(path: Path) -> tuple[list[dict[str, Any]], int]:
    rows: list[dict[str, Any]] = []
    bad = 0
    if not path.exists():
        return rows, bad
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                bad += 1
                continue
            if isinstance(rec, dict):
                rows.append(rec)
            else:
                bad += 1
    return rows, bad


def _resolve_rel(rel: str) -> Path | None:
    if not isinstance(rel, str) or not rel.strip():
        return None
    p = Path(rel)
    if p.is_absolute():
        return p if p.exists() else None
    cand = ROOT / p
    return cand if cand.exists() else None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def find_impl_code(rec: dict[str, Any], feature_dir: Path) -> tuple[str, str | None]:
    """Return (code, source_path). Prefers record['files'] then feature_dir."""
    for rel in rec.get("files") or []:
        p = _resolve_rel(rel)
        if p is not None and p.suffix == ".py":
            name = p.name.lower()
            if "test" in name or p.name.startswith("test_"):
                continue
            return _read_text(p), str(p)
    name = str(rec.get("name") or "").strip()
    if name:
        p = feature_dir / f"feat_{name}.py"
        if p.exists():
            return _read_text(p), str(p)
    return "", None


def find_test_code(rec: dict[str, Any]) -> str:
    for rel in rec.get("files") or []:
        p = _resolve_rel(rel)
        if p is not None and p.suffix == ".py":
            if p.name.startswith("test_") or "\\tests\\" in str(p) or "/tests/" in str(p):
                return _read_text(p)
    name = str(rec.get("name") or "").strip()
    if name:
        for d in TEST_ASSET_DIRS:
            if not d.is_dir():
                continue
            for cand in (d / f"test_feat_{name}.py", d / f"test_{name}.py"):
                if cand.exists():
                    return _read_text(cand)
        # fallback: real test files that call feature_registry.call('<name>', ...)
        hit = _find_test_by_call_site(name)
        if hit is not None:
            return _read_text(hit)
    return ""


_TEST_CALL_CACHE: dict[str, Path] | None = None


def _find_test_by_call_site(name: str) -> Path | None:
    global _TEST_CALL_CACHE
    if _TEST_CALL_CACHE is None:
        _TEST_CALL_CACHE = {}
        tests_root = ROOT / "tests"
        if tests_root.is_dir():
            for p in tests_root.rglob("test_*.py"):
                if p.stat().st_size > 200_000:
                    continue
                txt = _read_text(p)
                for m in _CALL_RE.finditer(txt):
                    _TEST_CALL_CACHE.setdefault(m.group(1), p)
    return _TEST_CALL_CACHE.get(name)


def collect_wiring_snippets(consumer_files: tuple[str, ...] = CONSUMER_FILES,
                            root: Path = ROOT) -> dict[str, list[dict[str, Any]]]:
    """Find real feature_registry.call wiring snippets in consumer files."""
    out: dict[str, list[dict[str, Any]]] = {}
    for rel in consumer_files:
        p = root / rel
        if not p.exists():
            continue
        lines = _read_text(p).splitlines()
        for idx, line in enumerate(lines):
            for m in _CALL_RE.finditer(line):
                name = m.group(1)
                lo = max(0, idx - 4)
                hi = min(len(lines), idx + 6)
                snippet = "\n".join(lines[lo:hi])
                out.setdefault(name, []).append({
                    "file": rel, "line": idx + 1, "snippet": snippet,
                })
    return out


def build_test_prompt(rec: dict[str, Any]) -> str:
    spec = rec.get("spec") if isinstance(rec.get("spec"), dict) else {}
    name = spec.get("name") or rec.get("name") or "unnamed_feature"
    lines = [f"# Contract test task: {name}"]
    for key, label in (("capability", "Capability"), ("signature", "Signature"),
                       ("acceptance", "Acceptance")):
        if spec.get(key):
            lines.append(f"## {label}\n{spec[key]}")
    cases_txt = _summarize_cases(rec.get("contract_cases"))
    if cases_txt:
        lines.append("## Contract cases\n" + cases_txt)
    lines.append("## Task\nWrite a pytest test module that calls feature_registry.call("
                 f"'{name}', ...) with deterministic contract cases and asserts the expected results. "
                 "Output test code only.")
    return "\n".join(lines)


def build_wiring_prompt(rec: dict[str, Any], wiring: dict[str, Any]) -> str:
    spec = rec.get("spec") if isinstance(rec.get("spec"), dict) else {}
    name = spec.get("name") or rec.get("name") or "unnamed_feature"
    lines = [f"# Wiring task: integrate {name}"]
    for key, label in (("capability", "Capability"), ("signature", "Signature"),
                       ("consumer", "Consumer")):
        if spec.get(key):
            lines.append(f"## {label}\n{spec[key]}")
    lines.append(f"## Target consumer file\n{wiring.get('file')} (near line {wiring.get('line')})")
    lines.append("## Task\nWrite the minimal fail-open integration snippet that calls "
                 f"feature_registry.call('{name}', ...) with the capability's arguments and "
                 "preserves existing behavior when the capability returns None/invalid output. "
                 "Output code only.")
    return "\n".join(lines)


def _summarize_cases(cases: Any, limit: int = 6) -> str:
    if not isinstance(cases, list) or not cases:
        return ""
    parts: list[str] = []
    for c in cases[:limit]:
        if isinstance(c, dict):
            args = c.get("args")
            expect = c.get("expect")
            try:
                a = json.dumps(args, ensure_ascii=False)
                e = json.dumps(expect, ensure_ascii=False)
            except Exception:
                continue
            parts.append(f"args={a} => expect={e}")
    return "\n".join(parts)


def build_prompt(rec: dict[str, Any], test_code: str = "") -> str:
    spec = rec.get("spec") if isinstance(rec.get("spec"), dict) else {}
    name = spec.get("name") or rec.get("name") or "unnamed_feature"
    lines = [f"# Capability: {name}"]
    if spec.get("capability"):
        lines.append(f"## Capability description\n{spec['capability']}")
    if spec.get("rationale"):
        lines.append(f"## Rationale\n{spec['rationale']}")
    if spec.get("signature"):
        lines.append(f"## Signature\n{spec['signature']}")
    if spec.get("acceptance"):
        lines.append(f"## Acceptance\n{spec['acceptance']}")
    if spec.get("consumer"):
        lines.append(f"## Consumer\n{spec['consumer']}")
    rubric = rec.get("behavior_rubric")
    if isinstance(rubric, list) and rubric:
        lines.append("## Behavior rubric\n" + "\n".join(f"- {r}" for r in rubric))
    cases_txt = _summarize_cases(rec.get("contract_cases"))
    if cases_txt:
        lines.append("## Contract cases\n" + cases_txt)
    if test_code:
        lines.append("## Contract test (excerpt)\n" + test_code[:1800])
    lines.append("## Task\nImplement a complete Python module `feat_<name>.py` exposing `run(...)` "
                 "that satisfies the signature, acceptance and contract cases above. Output code only.")
    return "\n".join(lines)


@dataclass
class ExportStats:
    ledger_rows: int = 0
    bad_lines: int = 0
    adopted_total: int = 0
    positive: int = 0
    preference: int = 0
    progress: int = 0
    filtered_no_impl: int = 0
    filtered_criteria: int = 0
    filtered_duplicate: int = 0
    filtered_progress_no_code: int = 0
    filtered_preference_no_counterpart: int = 0
    redacted_samples: int = 0
    missing_repeated_runs: int = 0
    missing_negative_flips: int = 0
    derived_repeated_runs: int = 0
    contract_test: int = 0
    filtered_test_missing: int = 0
    wiring: int = 0
    wiring_callsites: int = 0
    feedback_merged: int = 0
    feedback_skipped: int = 0
    rollout_pairs_read: int = 0


@dataclass
class Sample:
    id: str
    capability: str
    label: str
    prompt: str
    completion: str = ""
    chosen: str = ""
    rejected: str = ""
    weight: float = 1.0
    ts: float = 0.0
    split: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        base: dict[str, Any] = {
            "id": self.id,
            "capability": self.capability,
            "split": self.split,
            "label": self.label,
            "weight": round(float(self.weight), 4),
            "prompt": self.prompt,
            "meta": self.meta,
        }
        if self.label == "preference":
            base["chosen"] = self.chosen
            base["rejected"] = self.rejected
        else:
            base["completion"] = self.completion
        return base


def _record_ts(rec: dict[str, Any]) -> float:
    try:
        return float(rec.get("ts") or 0.0)
    except Exception:
        return 0.0


def _selfcheck_failures(rec: dict[str, Any]) -> list[int]:
    raw = rec.get("selfcheck_failures")
    if not isinstance(raw, list):
        return []
    out: list[int] = []
    for x in raw:
        try:
            out.append(int(x))
        except Exception:
            continue
    return out


def _progress_weight(failures: list[int], attempts: int) -> float:
    """VEL-style progress weight: higher when failures clearly decrease."""
    if failures:
        first = failures[0]
        last = failures[-1]
        if first > 0 and last < first:
            gain = (first - last) / float(first)
            return 1.0 + max(0.0, min(1.0, gain)) * 0.5
        if first == 0 and last == 0:
            return 1.1
    if attempts >= 2:
        return 1.0 + min(0.5, 0.15 * (attempts - 1))
    return 1.0


def build_samples(rows: list[dict[str, Any]], feature_dir: Path,
                  stats: ExportStats,
                  include_repo_assets: bool = False,
                  wiring_map: dict[str, list[dict[str, Any]]] | None = None,
                  feedback_path: Path | None = None,
                  rollout_path: Path | None = None) -> list[Sample]:
    by_name: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        nm = str(r.get("name") or "").strip()
        if nm:
            by_name.setdefault(nm, []).append(r)

    samples: list[Sample] = []
    seen_hashes: set[str] = set()
    adopted_by_name: dict[str, dict[str, Any]] = {}
    adopted_prompt_completion: dict[str, tuple[str, str, str]] = {}

    for name, recs in by_name.items():
        adopted = [r for r in recs if r.get("status") == "adopted"]
        if adopted:
            adopted_by_name[name] = adopted[-1]
        else:
            stats.adopted_total += 0
    stats.adopted_total = sum(1 for r in rows if r.get("status") == "adopted")

    # --- positive samples from adopted features ---
    for rec in rows:
        if rec.get("status") != "adopted":
            continue
        name = str(rec.get("name") or "").strip()
        if not name:
            continue
        recs_same = by_name.get(name, [])
        adopted_same = [r for r in recs_same if r.get("status") == "adopted"]
        if "repeated_runs" in rec:
            try:
                repeated = int(rec.get("repeated_runs") or 0)
            except Exception:
                repeated = 0
        else:
            stats.missing_repeated_runs += 1
            repeated = len(adopted_same)
            if repeated > 1:
                stats.derived_repeated_runs += 1
        if "negative_flips" in rec:
            try:
                neg_flips = int(rec.get("negative_flips") or 0)
            except Exception:
                neg_flips = 0
        else:
            stats.missing_negative_flips += 1
            neg_flips = 0
        if not (repeated >= 2 or neg_flips == 0):
            stats.filtered_criteria += 1
            continue
        code, src = find_impl_code(rec, feature_dir)
        if not code.strip():
            stats.filtered_no_impl += 1
            continue
        test_code = find_test_code(rec)
        raw_prompt = build_prompt(rec, test_code)
        prompt = sanitize_text(raw_prompt)
        completion = sanitize_text(code)
        if prompt != raw_prompt or completion != code:
            stats.redacted_samples += 1
        h = sha256_text(f"{name}::{prompt}::{completion}")
        if h in seen_hashes:
            stats.filtered_duplicate += 1
            continue
        seen_hashes.add(h)
        weight = 1.0 + (0.1 if repeated >= 2 else 0.0)
        meta = {
            "round": rec.get("round"),
            "ts": _record_ts(rec),
            "source_status": "adopted",
            "repeated_runs": repeated,
            "negative_flips": neg_flips,
            "attempts_impl": rec.get("attempts_impl"),
            "selfcheck_failures": _selfcheck_failures(rec),
            "source_file": sanitize_text(src or ""),
        }
        s = Sample(
            id=f"pos-{name}-{sha256_text(h)[:10]}",
            capability=name,
            label="positive",
            prompt=prompt,
            completion=completion,
            weight=weight,
            ts=_record_ts(rec),
            meta=meta,
        )
        samples.append(s)
        stats.positive += 1
        adopted_prompt_completion[name] = (prompt, completion, sanitize_text(src or ""))

        if include_repo_assets:
            if test_code.strip():
                tp = sanitize_text(build_test_prompt(rec))
                tc = sanitize_text(test_code)
                if tp != build_test_prompt(rec) or tc != test_code:
                    stats.redacted_samples += 1
                th = sha256_text(f"test-{name}::{tp}::{tc}")
                if th in seen_hashes:
                    stats.filtered_duplicate += 1
                else:
                    seen_hashes.add(th)
                    samples.append(Sample(
                        id=f"test-{name}-{sha256_text(th)[:10]}",
                        capability=name, label="positive", prompt=tp, completion=tc,
                        weight=1.0, ts=_record_ts(rec),
                        meta={"round": rec.get("round"), "ts": _record_ts(rec),
                              "source_status": "adopted_test", "sample_kind": "contract_test",
                              "source_file": sanitize_text(
                                  f"tests/unit/evolved_features/test_feat_{name}.py")},
                    ))
                    stats.contract_test += 1
                    stats.positive += 1
            else:
                stats.filtered_test_missing += 1

            for w in (wiring_map or {}).get(name, []):
                wp = sanitize_text(build_wiring_prompt(rec, w))
                wc = sanitize_text(w.get("snippet") or "")
                if not wc.strip():
                    continue
                wh = sha256_text(f"wire-{name}-{w.get('file')}-{w.get('line')}::{wp}::{wc}")
                if wh in seen_hashes:
                    stats.filtered_duplicate += 1
                    continue
                seen_hashes.add(wh)
                samples.append(Sample(
                    id=f"wire-{name}-{sha256_text(wh)[:10]}",
                    capability=name, label="positive", prompt=wp, completion=wc,
                    weight=1.1, ts=_record_ts(rec),
                    meta={"round": rec.get("round"), "ts": _record_ts(rec),
                          "source_status": "wiring", "sample_kind": "wiring",
                          "wiring_file": w.get("file"), "wiring_line": w.get("line")},
                ))
                stats.wiring += 1
                stats.wiring_callsites += 1
                stats.positive += 1

    # --- preference / negative samples: rejected or selfcheck-failed vs fixed ---
    for name, (pos_prompt, pos_completion, _pos_src) in adopted_prompt_completion.items():
        recs = by_name.get(name, [])
        negatives = [r for r in recs if r.get("status") != "adopted"]
        # prefer records that actually failed selfcheck / were rejected
        neg_found = False
        for neg in negatives:
            status = status_of(neg)
            if status not in ("rejected", "swept", "duplicate"):
                continue
            code, _src = find_impl_code(neg, feature_dir)
            reason = neg.get("reason") or neg.get("rewrite_reason") or ""
            failures = _selfcheck_failures(neg)
            if code.strip():
                rejected_text = sanitize_text(code)
            elif reason or failures:
                bits = []
                if failures:
                    bits.append("selfcheck_failures=" + json.dumps(failures, ensure_ascii=False))
                if neg.get("attempts_impl") is not None:
                    bits.append(f"attempts_impl={neg.get('attempts_impl')}")
                if reason:
                    bits.append("reason=" + sanitize_text(str(reason))[:1200])
                rejected_text = "\n".join(bits)
            else:
                continue
            h = sha256_text(f"pref-{name}::{pos_prompt}::{pos_completion}::{rejected_text}")
            if h in seen_hashes:
                stats.filtered_duplicate += 1
                continue
            seen_hashes.add(h)
            weight = 1.5 if failures else 1.2
            if failures and len(failures) >= 2 and failures[-1] < failures[0]:
                weight += 0.3
            meta = {
                "round": neg.get("round"),
                "ts": _record_ts(neg),
                "source_status": status,
                "attempts_impl": neg.get("attempts_impl"),
                "selfcheck_failures": failures,
                "negative_reason": sanitize_text(str(reason))[:300],
            }
            samples.append(Sample(
                id=f"pref-{name}-{sha256_text(h)[:10]}",
                capability=name,
                label="preference",
                prompt=pos_prompt,
                chosen=pos_completion,
                rejected=rejected_text,
                weight=weight,
                ts=_record_ts(neg),
                meta=meta,
            ))
            stats.preference += 1
            neg_found = True
        if not neg_found and not any(
            s.label == "positive" and s.capability == name for s in samples
        ):
            stats.filtered_preference_no_counterpart += 1

    # --- multi-round progress samples ---
    for name, recs in by_name.items():
        for rec in recs:
            failures = _selfcheck_failures(rec)
            try:
                attempts = int(rec.get("attempts_impl") or 0)
            except Exception:
                attempts = 0
            if not (len(failures) >= 2 or attempts >= 2):
                continue
            code, src = find_impl_code(rec, feature_dir)
            if not code.strip():
                stats.filtered_progress_no_code += 1
                continue
            test_code = find_test_code(rec)
            prompt = sanitize_text(build_prompt(rec, test_code))
            completion = sanitize_text(code)
            h = sha256_text(f"prog-{name}::{prompt}::{completion}::{failures}::{attempts}")
            if h in seen_hashes:
                stats.filtered_duplicate += 1
                continue
            seen_hashes.add(h)
            weight = _progress_weight(failures, attempts)
            meta = {
                "round": rec.get("round"),
                "ts": _record_ts(rec),
                "source_status": status_of(rec),
                "attempts_impl": attempts,
                "selfcheck_failures": failures,
                "rewrite_reason": sanitize_text(str(rec.get("rewrite_reason") or ""))[:300],
                "source_file": sanitize_text(src or ""),
                "progress_weight": round(weight, 4),
            }
            samples.append(Sample(
                id=f"prog-{name}-{sha256_text(h)[:10]}",
                capability=name,
                label="progress",
                prompt=prompt,
                completion=completion,
                weight=weight,
                ts=_record_ts(rec),
                meta=meta,
            ))
            stats.progress += 1

    # --- coevolve adapter feedback / paired rollout results (if present) ---
    if rollout_path is not None and rollout_path.is_file():
        try:
            pairs = [json.loads(l) for l in rollout_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            pairs = []
        stats.rollout_pairs_read += len(pairs)
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            task = pair.get("task") if isinstance(pair.get("task"), dict) else {}
            prompt = sanitize_text(str(task.get("prompt") or ""))
            cap = str(task.get("capability") or "")
            if not prompt or not cap:
                stats.feedback_skipped += 1
                continue
            bpass = bool(pair.get("base_pass"))
            apass = bool(pair.get("adapter_pass"))
            task_meta = task.get("meta") if isinstance(task.get("meta"), dict) else {}
            if apass and not bpass:
                completion = sanitize_text(str(pair.get("adapter_output") or ""))
                if not completion.strip():
                    stats.feedback_skipped += 1
                    continue
                h = sha256_text(f"fb-win-{cap}::{prompt}::{completion}")
                if h in seen_hashes:
                    stats.filtered_duplicate += 1
                    continue
                seen_hashes.add(h)
                w = 1.0 + 0.25 * float(_progress_weight(
                    _selfcheck_failures({"selfcheck_failures": task_meta.get("selfcheck_failures")}),
                    int(task_meta.get("attempts_impl") or 0)) - 1.0)
                samples.append(Sample(
                    id=f"fb-win-{cap}-{sha256_text(h)[:10]}", capability=cap,
                    label="positive", prompt=prompt, completion=completion,
                    weight=round(w, 4), ts=float(task_meta.get("ts") or 0.0),
                    meta={"source": "coevolve_rollout", "sample_kind": "adapter_win",
                          "base_pass": False, "adapter_pass": True},
                ))
                stats.feedback_merged += 1
            elif bpass and not apass:
                chosen = sanitize_text(str(pair.get("base_output") or ""))
                rejected = sanitize_text(str(pair.get("adapter_output") or ""))
                if not chosen.strip() or not rejected.strip():
                    stats.feedback_skipped += 1
                    continue
                h = sha256_text(f"fb-loss-{cap}::{prompt}::{chosen}::{rejected}")
                if h in seen_hashes:
                    stats.filtered_duplicate += 1
                    continue
                seen_hashes.add(h)
                samples.append(Sample(
                    id=f"fb-loss-{cap}-{sha256_text(h)[:10]}", capability=cap,
                    label="preference", prompt=prompt, chosen=chosen, rejected=rejected,
                    weight=1.2, ts=float(task_meta.get("ts") or 0.0),
                    meta={"source": "coevolve_rollout", "sample_kind": "negative",
                          "base_pass": True, "adapter_pass": False},
                ))
                stats.feedback_merged += 1
            else:
                stats.feedback_skipped += 1

    if feedback_path is not None and feedback_path.is_file():
        try:
            rows_fb = [json.loads(l) for l in feedback_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except Exception:
            rows_fb = []
        for rec in rows_fb:
            if not isinstance(rec, dict):
                continue
            label = str(rec.get("label") or "")
            cap = str(rec.get("capability") or "coevolve_feedback")
            prompt = sanitize_text(str(rec.get("prompt") or ""))
            if not prompt.strip():
                stats.feedback_skipped += 1
                continue
            ts_val = rec.get("ts")
            if ts_val is None and isinstance(rec.get("meta"), dict):
                ts_val = rec["meta"].get("ts")
            try:
                ts_val = float(ts_val or 0.0)
            except Exception:
                ts_val = 0.0
            weight = float(rec.get("weight") or 1.0)
            if label in ("adapter_win", "positive"):
                completion = sanitize_text(str(rec.get("completion") or rec.get("chosen") or ""))
                if not completion.strip():
                    stats.feedback_skipped += 1
                    continue
                h = sha256_text(f"fb-{label}-{cap}::{prompt}::{completion}")
                if h in seen_hashes:
                    stats.filtered_duplicate += 1
                    continue
                seen_hashes.add(h)
                samples.append(Sample(
                    id=f"fb-{cap}-{sha256_text(h)[:10]}", capability=cap,
                    label="positive", prompt=prompt, completion=completion,
                    weight=weight, ts=ts_val,
                    meta={"source": "coevolve_feedback", "sample_kind": "adapter_win",
                          "original_label": label},
                ))
                stats.feedback_merged += 1
            elif label in ("negative", "preference"):
                chosen = sanitize_text(str(rec.get("chosen") or ""))
                rejected = sanitize_text(str(rec.get("rejected") or ""))
                if not chosen.strip() or not rejected.strip():
                    stats.feedback_skipped += 1
                    continue
                h = sha256_text(f"fb-{label}-{cap}::{prompt}::{chosen}::{rejected}")
                if h in seen_hashes:
                    stats.filtered_duplicate += 1
                    continue
                seen_hashes.add(h)
                samples.append(Sample(
                    id=f"fb-{cap}-{sha256_text(h)[:10]}", capability=cap,
                    label="preference", prompt=prompt, chosen=chosen, rejected=rejected,
                    weight=weight, ts=ts_val,
                    meta={"source": "coevolve_feedback", "sample_kind": "negative",
                          "original_label": label},
                ))
                stats.feedback_merged += 1
            else:
                stats.feedback_skipped += 1

    return samples


def status_of(rec: dict[str, Any]) -> str:
    return str(rec.get("status") or "")


def assign_splits(samples: list[Sample], val_ratio: float = 0.2) -> list[str]:
    """Group-level time split: later capabilities go to val; no capability overlap."""
    caps: dict[str, float] = {}
    for s in samples:
        caps[s.capability] = max(caps.get(s.capability, 0.0), s.ts)
    ordered = sorted(caps.items(), key=lambda kv: (kv[1], kv[0]))
    if len(ordered) < 2 or not samples:
        return []
    n_val = max(1, int(round(len(ordered) * max(0.0, min(0.5, val_ratio)))))
    n_val = min(n_val, len(ordered) - 1)
    val_caps = {name for name, _ in ordered[-n_val:]}
    for s in samples:
        s.split = "val" if s.capability in val_caps else "train"
    return sorted(val_caps)


def export_dataset(ledger: Path = DEFAULT_LEDGER, feature_dir: Path = DEFAULT_FEATURE_DIR,
                   out_dir: Path = DEFAULT_OUT_DIR, val_ratio: float = 0.2,
                   include_repo_assets: bool | None = None,
                   feedback_path: Path | None = None,
                   rollout_path: Path | None = None) -> dict[str, Any]:
    if include_repo_assets is None:
        try:
            include_repo_assets = feature_dir.resolve() == DEFAULT_FEATURE_DIR.resolve()
        except Exception:
            include_repo_assets = False
    if include_repo_assets:
        if feedback_path is None:
            feedback_path = DEFAULT_FEEDBACK_PATH
        if rollout_path is None:
            rollout_path = DEFAULT_ROLLOUT_PATH
    rows, bad = load_ledger(ledger)
    stats = ExportStats(ledger_rows=len(rows), bad_lines=bad)
    wiring_map = collect_wiring_snippets() if include_repo_assets else {}
    samples = build_samples(rows, feature_dir, stats,
                            include_repo_assets=include_repo_assets,
                            wiring_map=wiring_map,
                            feedback_path=feedback_path,
                            rollout_path=rollout_path)
    val_caps = assign_splits(samples, val_ratio=val_ratio)

    train = [s for s in samples if s.split == "train"]
    val = [s for s in samples if s.split == "val"]
    # deterministic ordering
    train.sort(key=lambda s: (s.ts, s.capability, s.label, s.id))
    val.sort(key=lambda s: (s.ts, s.capability, s.label, s.id))

    out_dir.mkdir(parents=True, exist_ok=True)
    dataset_path = out_dir / "dataset.jsonl"
    manifest_path = out_dir / "manifest.json"
    train_path = out_dir / "train.jsonl"
    val_path = out_dir / "val.jsonl"

    all_records = [s.to_record() for s in train + val]
    dataset_text = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in all_records)
    dataset_path.write_text(dataset_text, encoding="utf-8")
    train_path.write_text(
        "".join(json.dumps(s.to_record(), ensure_ascii=False, sort_keys=True) + "\n" for s in train),
        encoding="utf-8",
    )
    val_path.write_text(
        "".join(json.dumps(s.to_record(), ensure_ascii=False, sort_keys=True) + "\n" for s in val),
        encoding="utf-8",
    )

    val_cap_set = set(val_caps)
    train_cap_set = {s.capability for s in train}
    leak = sorted(val_cap_set & train_cap_set)
    insufficient = bool(len(train) == 0 or len(val) == 0 or stats.adopted_total < MIN_ADOPTED_FOR_READY or stats.positive < MIN_ADOPTED_FOR_READY)

    manifest = {
        "schema": SCHEMA_VERSION,
        "source": {"ledger": sanitize_text(str(ledger.name)), "ledger_rows": stats.ledger_rows,
                   "bad_lines": stats.bad_lines},
        "dataset_hash": sha256_text(dataset_text),
        "counts": {
            "total": len(all_records),
            "train": len(train),
            "val": len(val),
            "by_label": {
                "positive": sum(1 for s in samples if s.label == "positive"),
                "preference": sum(1 for s in samples if s.label == "preference"),
                "progress": sum(1 for s in samples if s.label == "progress"),
            },
            "adopted_total": stats.adopted_total,
        },
        "source_distribution": {
            "adopted_impl": stats.positive - stats.contract_test - stats.wiring,
            "contract_test": stats.contract_test,
            "wiring": stats.wiring,
            "wiring_callsites": stats.wiring_callsites,
            "preference": stats.preference,
            "progress": stats.progress,
            "feedback_merged": stats.feedback_merged,
            "rollout_pairs_read": stats.rollout_pairs_read,
            "repo_assets_scanned": bool(include_repo_assets),
        },
        "splits": {
            "method": "capability-grouped-latest-timestamp",
            "val_ratio": val_ratio,
            "val_capabilities": sorted(val_cap_set),
            "train_capabilities": sorted(train_cap_set),
            "leak": leak,
            "no_leak": len(leak) == 0,
        },
        "filters": {
            "filtered_no_impl": stats.filtered_no_impl,
            "filtered_criteria": stats.filtered_criteria,
            "filtered_duplicate": stats.filtered_duplicate,
            "filtered_progress_no_code": stats.filtered_progress_no_code,
            "filtered_preference_no_counterpart": stats.filtered_preference_no_counterpart,
            "filtered_test_missing": stats.filtered_test_missing,
            "feedback_skipped": stats.feedback_skipped,
            "redacted_samples": stats.redacted_samples,
            "missing_repeated_runs": stats.missing_repeated_runs,
            "missing_negative_flips": stats.missing_negative_flips,
            "derived_repeated_runs": stats.derived_repeated_runs,
        },
        "insufficient": insufficient,
        "note": ("Sample count below readiness threshold or a split is empty; do not treat as sufficient training data."
                 if insufficient else "Dataset ready."),
        "files": {"dataset": dataset_path.name, "train": train_path.name, "val": val_path.name},
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Export RSI trajectory dataset")
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--features-dir", default=str(DEFAULT_FEATURE_DIR))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--val-ratio", type=float, default=0.2)
    ap.add_argument("--no-repo-assets", action="store_true")
    ap.add_argument("--feedback", default=str(DEFAULT_FEEDBACK_PATH))
    ap.add_argument("--rollout", default=str(DEFAULT_ROLLOUT_PATH))
    args = ap.parse_args(argv)
    manifest = export_dataset(
        Path(args.ledger), Path(args.features_dir), Path(args.out_dir), args.val_ratio,
        include_repo_assets=not args.no_repo_assets,
        feedback_path=Path(args.feedback), rollout_path=Path(args.rollout),
    )
    print(json.dumps({k: manifest[k] for k in ("dataset_hash", "counts", "splits", "insufficient")},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
