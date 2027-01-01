# -*- coding: utf-8 -*-
"""P4-D：harness 级进化最小实现（RHE/Onus 式预注册配对评估）。

- 对一条 prompt/rubric 变体：同一组 cases 跑 baseline vs variant，要求
  variant 修复数 > 破坏数、negative_flips == 0、negative control 不退化；
  通过才写入候选（status=candidate），失败仍保留完整决策记录（status=rejected）。
- 不修改任何生产 prompt 常量；仅向数据账本只追加预注册行与决策行。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER = ROOT / "auto_evolve" / "engine" / "data" / "harness_evolution.jsonl"
DEFAULT_VARIANTS_PATH = ROOT / "auto_evolve" / "engine" / "data" / "harness_variants.json"

#: harness 级进化的四个可进化分面 H=(p, G, K, M)：提示词 / 子代理 / 技能 / 记忆。
#: 冻结留出契约（tests/unit/frozen_holdout/test_frozen_contracts.py）把该元组当
#: 结构性接口断言：分面集合变了就是契约破坏，不是普通重构。
VALID_KINDS: tuple[str, ...] = ("prompt", "subagent", "skill", "memory")

#: 未验证经验进入 active 前的最低置信度下限（0 < x <= 1）。
#: 冻结契约断言其 > 0：否则「未验证也能上线」的门形同虚设。
VERIFY_CONFIDENCE_FLOOR: float = 0.5

Evaluator = Callable[[str, Dict[str, Any]], bool]


def _ledger_path(ledger_path: Optional[Path] = None) -> Path:
    if ledger_path is not None:
        return Path(ledger_path)
    override = os.environ.get("YZT_HARNESS_EVOLUTION_LEDGER", "").strip()
    return Path(override) if override else DEFAULT_LEDGER


def _append(ledger_path: Optional[Path], row: Dict[str, Any]) -> None:
    path = _ledger_path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _read_rows(ledger_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = _ledger_path(ledger_path)
    if not path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                out.append(obj)
    except OSError:
        return []
    return out


def _cases_digest(cases: List[Dict[str, Any]],
                  controls: List[Dict[str, Any]]) -> str:
    payload = json.dumps({"cases": cases, "controls": controls},
                         ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def preregister_variant(variant_id: str, variant: Dict[str, Any],
                        cases: List[Dict[str, Any]],
                        controls: Optional[List[Dict[str, Any]]] = None,
                        ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    """预注册：在评估前固定用例集、negative controls 与通过判据（只追加）。"""
    criteria = {
        "variant_fixes_gt_breaks": True,
        "negative_flips_eq_0": True,
        "negative_control_no_degradation": True,
    }
    row = {
        "ts": time.time(), "status": "preregistered",
        "variant_id": str(variant_id), "variant": dict(variant or {}),
        "case_ids": [str(c.get("id") or "") for c in cases],
        "control_ids": [str(c.get("id") or "") for c in (controls or [])],
        "cases_digest": _cases_digest(cases, controls or []),
        "criteria": criteria,
    }
    _append(ledger_path, row)
    return row


def _outcomes(cases: List[Dict[str, Any]], baseline_prompt: str,
              variant_prompt: str, evaluator: Optional[Evaluator]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for c in cases:
        if evaluator is not None:
            b = bool(evaluator(baseline_prompt, c))
            v = bool(evaluator(variant_prompt, c))
        else:
            b = bool(c.get("baseline_pass"))
            v = bool(c.get("variant_pass"))
        out.append({"id": str(c.get("id") or ""), "baseline": b, "variant": v})
    return out


def _prompts(variant: Dict[str, Any]) -> tuple[str, str]:
    baseline = str(variant.get("baseline_prompt")
                   or variant.get("baseline") or "")
    candidate = str(variant.get("prompt")
                    or variant.get("variant_prompt")
                    or variant.get("variant") or "")
    return baseline, candidate


def evaluate_variant(
    variant_id: str,
    variant: Dict[str, Any],
    cases: List[Dict[str, Any]],
    controls: Optional[List[Dict[str, Any]]] = None,
    evaluator: Optional[Evaluator] = None,
    ledger_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """预注册 + 配对评估；通过写 candidate，失败写 rejected，均只追加。"""
    controls = list(controls or [])
    prereg = preregister_variant(variant_id, variant, cases, controls, ledger_path)
    baseline_prompt, variant_prompt = _prompts(variant or {})
    case_pairs = _outcomes(cases, baseline_prompt, variant_prompt, evaluator)
    control_pairs = _outcomes(controls, baseline_prompt, variant_prompt, evaluator)

    variant_fixes = sum(1 for p in case_pairs if not p["baseline"] and p["variant"])
    variant_breaks = sum(1 for p in case_pairs if p["baseline"] and not p["variant"])
    negative_flips = variant_breaks
    control_degraded = [p for p in control_pairs if p["baseline"] and not p["variant"]]
    control_fixes = sum(1 for p in control_pairs if not p["baseline"] and p["variant"])
    metrics = {
        "case_count": len(case_pairs),
        "control_count": len(control_pairs),
        "variant_fixes": variant_fixes,
        "variant_breaks": variant_breaks,
        "negative_flips": negative_flips,
        "control_degraded": len(control_degraded),
        "control_fixes": control_fixes,
        "net_fix": variant_fixes - variant_breaks,
    }
    reasons: List[str] = []
    if not (variant_fixes > variant_breaks):
        reasons.append("variant_fixes_not_gt_breaks")
    if negative_flips != 0:
        reasons.append("negative_flips")
    if control_degraded:
        reasons.append("negative_control_degraded")
    accepted = not reasons
    decision = {
        "ts": time.time(),
        "status": "candidate" if accepted else "rejected",
        "variant_id": str(variant_id),
        "variant": dict(variant or {}),
        "prereg_digest": prereg["cases_digest"],
        "metrics": metrics,
        "cases": case_pairs,
        "controls": control_pairs,
        "reasons": reasons,
        "decision": "accept" if accepted else "reject",
        "candidate_written": bool(accepted),
    }
    _append(ledger_path, decision)
    return decision


# ---------------------------------------------------------------------------
# P5-B: variant registry + production prompt selection + ASSAY activation.
# Default disabled (YZT_HARNESS_EVOLUTION != "1" -> original prompt unchanged).
# ---------------------------------------------------------------------------
def _variants_path(variants_path: Optional[Path] = None) -> Path:
    if variants_path is not None:
        return Path(variants_path)
    override = os.environ.get("YZT_HARNESS_VARIANTS_PATH", "").strip()
    return Path(override) if override else DEFAULT_VARIANTS_PATH


def _harness_enabled() -> bool:
    if os.environ.get("YZT_HARNESS_EVOLUTION", "").strip() != "1":
        return False
    if os.environ.get("YZT_HARNESS_EVOLUTION_ROLLBACK", "").strip() in ("1", "true", "yes"):
        return False
    return True


def load_variants_registry(variants_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = _variants_path(variants_path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        items = data.get("variants")
    else:
        items = data
    if not isinstance(items, list):
        return []
    return [dict(v) for v in items if isinstance(v, dict)]


def _save_variants_registry(variants: List[Dict[str, Any]],
                            variants_path: Optional[Path] = None) -> None:
    path = _variants_path(variants_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"variants": variants}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)


def get_active_variant(target: str = "",
                       ledger_path: Optional[Path] = None,
                       variants_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    """Return the latest active (and not rolled back) variant for target, if any."""
    active: Optional[Dict[str, Any]] = None
    active_ts = -1.0
    for row in load_variants_registry(variants_path):
        if row.get("status") != "active":
            continue
        row_target = str(row.get("target", "") or "")
        if target and row_target and row_target != target:
            continue
        ts = float(row.get("activated_ts") or row.get("ts") or 0.0)
        if ts >= active_ts:
            active, active_ts = row, ts
    if active is not None:
        return active
    # Ledger fallback: only rows written as status=active by this module.
    for row in _read_rows(ledger_path):
        if row.get("status") != "active":
            continue
        row_target = str(row.get("target", "") or "")
        if target and row_target and row_target != target:
            continue
        ts = float(row.get("ts") or 0.0)
        if ts >= active_ts:
            active, active_ts = row, ts
    return active


def apply_prompt_variant(base_prompt: str, target: str = "",
                         variants_path: Optional[Path] = None,
                         ledger_path: Optional[Path] = None) -> str:
    """Apply an approved active variant to a production prompt.

    Returns base_prompt unchanged unless YZT_HARNESS_EVOLUTION=1, no rollback
    env, and an active variant exists for target.
    """
    if not _harness_enabled():
        return base_prompt
    variant = get_active_variant(target, ledger_path=ledger_path,
                                 variants_path=variants_path)
    if not variant:
        return base_prompt
    prefix = str(variant.get("prompt_prefix", "") or "")
    suffix = str(variant.get("prompt_suffix", "") or "")
    replacement = str(variant.get("prompt", "") or "")
    # A variant may append/prepend (production-friendly) or replace wholesale.
    if prefix or suffix:
        return prefix + base_prompt + suffix
    if replacement:
        return replacement
    return base_prompt


def rollback_variant(variant_id: str,
                     variants_path: Optional[Path] = None) -> Dict[str, Any]:
    """Mark a variant rolled_back in the registry (original prompt takes effect)."""
    variants = load_variants_registry(variants_path)
    changed = False
    for row in variants:
        if str(row.get("variant_id")) == str(variant_id) and row.get("status") == "active":
            row["status"] = "rolled_back"
            row["rolled_back_ts"] = time.time()
            changed = True
    if changed:
        _save_variants_registry(variants, variants_path)
    return {"variant_id": str(variant_id), "changed": changed}


def evaluate_assay_variant(
    variant_id: str,
    variant: Dict[str, Any],
    failure_cases: List[Dict[str, Any]],
    controls: Optional[List[Dict[str, Any]]] = None,
    unseen_cases: Optional[List[Dict[str, Any]]] = None,
    evaluator: Optional[Evaluator] = None,
    ledger_path: Optional[Path] = None,
    variants_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """ASSAY-style paired on/off validation before activating a variant.

    Stages:
      1) failure-branch cases: variant fixes > breaks and negative_flips == 0
      2) negative controls: baseline-passing cases must not degrade
      3) unseen validation cases: no degradation; if baseline failed any,
         variant must fix at least one and break none
    Pass -> append status=active decision + activate registry row.
    Fail -> append status=rejected decision (append-only); never active.
    """
    controls = list(controls or [])
    unseen = list(unseen_cases or [])
    prereg = preregister_variant(variant_id, variant,
                                 list(failure_cases) + list(unseen),
                                 controls, ledger_path)
    baseline_prompt, variant_prompt = _prompts(variant or {})
    fail_pairs = _outcomes(failure_cases, baseline_prompt, variant_prompt, evaluator)
    ctrl_pairs = _outcomes(controls, baseline_prompt, variant_prompt, evaluator)
    unseen_pairs = _outcomes(unseen, baseline_prompt, variant_prompt, evaluator)

    def _counts(pairs: List[Dict[str, Any]]) -> Dict[str, int]:
        fixes = sum(1 for p in pairs if not p["baseline"] and p["variant"])
        breaks = sum(1 for p in pairs if p["baseline"] and not p["variant"])
        return {"fixes": fixes, "breaks": breaks}

    fc = _counts(fail_pairs)
    cc = _counts(ctrl_pairs)
    uc = _counts(unseen_pairs)
    unseen_baseline_fails = sum(1 for p in unseen_pairs if not p["baseline"])
    metrics = {
        "failure_case_count": len(fail_pairs),
        "control_count": len(ctrl_pairs),
        "unseen_count": len(unseen_pairs),
        "variant_fixes": fc["fixes"],
        "variant_breaks": fc["breaks"],
        "negative_flips": fc["breaks"],
        "control_degraded": cc["breaks"],
        "control_fixes": cc["fixes"],
        "unseen_fixes": uc["fixes"],
        "unseen_breaks": uc["breaks"],
        "unseen_baseline_fails": unseen_baseline_fails,
        "net_fix": fc["fixes"] - fc["breaks"],
    }
    reasons: List[str] = []
    if not (fc["fixes"] > fc["breaks"]):
        reasons.append("variant_fixes_not_gt_breaks")
    if fc["breaks"] != 0:
        reasons.append("negative_flips")
    if cc["breaks"] != 0:
        reasons.append("negative_control_degraded")
    if uc["breaks"] != 0:
        reasons.append("unseen_degraded")
    if unseen_baseline_fails > 0 and not (uc["fixes"] > 0 and uc["fixes"] > uc["breaks"]):
        reasons.append("unseen_not_fixed")
    if not unseen:
        reasons.append("unseen_cases_missing")
    accepted = not reasons
    decision = {
        "ts": time.time(),
        "status": "active" if accepted else "rejected",
        "variant_id": str(variant_id),
        "variant": dict(variant or {}),
        "target": str(variant.get("target", "") or ""),
        "prereg_digest": prereg["cases_digest"],
        "metrics": metrics,
        "failure_cases": fail_pairs,
        "controls": ctrl_pairs,
        "unseen_cases": unseen_pairs,
        "reasons": reasons,
        "decision": "activate" if accepted else "reject",
        "activated": bool(accepted),
    }
    _append(ledger_path, decision)
    if accepted:
        variants = load_variants_registry(variants_path)
        replaced = False
        for idx, row in enumerate(variants):
            if str(row.get("variant_id")) == str(variant_id):
                new_row = dict(row)
                new_row.update(dict(variant or {}))
                new_row.update({"variant_id": str(variant_id), "status": "active",
                                "activated_ts": decision["ts"],
                                "metrics": metrics})
                variants[idx] = new_row
                replaced = True
                break
        if not replaced:
            new_row = dict(variant or {})
            new_row.update({"variant_id": str(variant_id), "status": "active",
                            "activated_ts": decision["ts"], "metrics": metrics})
            variants.append(new_row)
        _save_variants_registry(variants, variants_path)
    return decision


def query_variants(status: Optional[str] = None,
                   ledger_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """查询决策/候选记录（可按 status=candidate|rejected 过滤）。"""
    rows = [r for r in _read_rows(ledger_path)
            if r.get("status") in ("candidate", "rejected")]
    if status is not None:
        rows = [r for r in rows if r.get("status") == status]
    return rows
