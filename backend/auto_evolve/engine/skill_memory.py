# -*- coding: utf-8 -*-
"""P4-C：记忆分层（快慢双速技能库）+ 证据门控 + 环境指纹漂移重验证。

最小可行实现与边界：
- 账本只追加：技能成熟度/漂移重验证只写事件行，不改历史 adopted 行；缺 maturity 字段的
  旧行按 always-on ``core`` 兼容（不误伤现存 adopted 能力）。
- 证据门控：长期记忆写入前要求同一能力的 >=2 条独立 passed 证据；单次成功只记候选。
- 指纹落盘/读取走可配置目录（默认 engine/data，测试可用 ``YZT_SKILL_MEMORY_DIR`` 或显式参数隔离）。
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.skill_memory")

ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = ROOT / "auto_evolve" / "engine" / "data"
LEDGER = DATA_DIR / "feature_foundry.jsonl"
FEATURES_DIR = ROOT / "auto_evolve" / "engine" / "features"

MATURITY_PROBATIONARY = "probationary"
MATURITY_CORE = "core"

_DEP_PACKAGES = (
    "pytest", "pytest-asyncio", "pytest-cov", "pytest-xdist",
    "pydantic", "numpy", "requests", "httpx", "fastapi",
)
_EVIDENCE_MIN = 2


def _data_dir() -> Path:
    override = os.environ.get("YZT_SKILL_MEMORY_DIR", "").strip()
    return Path(override) if override else DATA_DIR


def _ledger_path(ledger_path: Optional[Path] = None) -> Path:
    return Path(ledger_path) if ledger_path else LEDGER


def _store_path(store_path: Optional[Path] = None) -> Path:
    if store_path is not None:
        return Path(store_path)
    override = os.environ.get("YZT_SKILL_MEMORY_STORE", "").strip()
    return Path(override) if override else _data_dir() / "skill_memory_store.json"


def _fingerprint_path(path: Optional[Path] = None) -> Path:
    if path is not None:
        return Path(path)
    override = os.environ.get("YZT_SKILL_MEMORY_FINGERPRINT", "").strip()
    return Path(override) if override else _data_dir() / "skill_memory_fingerprint.json"


def _read_rows(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not path.is_file():
        return rows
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
                rows.append(obj)
    except OSError:
        return []
    return rows


def _append_row(path: Path, row: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ---------------------------------------------------------------------------
# 1) 快慢双速技能库
# ---------------------------------------------------------------------------
def initial_adoption_fields(negative_flips: int = 0,
                            heldout_passed: bool = False) -> Dict[str, Any]:
    """新 adopted 账本行的初始成熟度字段（fast wake：先 probationary）。"""
    return {
        "maturity": MATURITY_PROBATIONARY,
        "heldout_passed": bool(heldout_passed),
        "negative_flips": int(negative_flips or 0),
    }


def _adoption_rows(rows: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    adopted: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        if row.get("status") == "adopted" and row.get("name"):
            adopted[str(row["name"])] = row
    return adopted


def skill_maturity(name: str, ledger_path: Optional[Path] = None) -> Optional[str]:
    """查询能力成熟度：事件行最新为准；旧 adopted 行缺字段按 core 兼容。"""
    rows = _read_rows(_ledger_path(ledger_path))
    latest_event: Optional[str] = None
    adopted_row: Optional[Dict[str, Any]] = None
    for row in rows:
        nm = str(row.get("name") or "")
        if nm != name:
            continue
        if row.get("status") in ("skill_maturity", "drift_revalidation") and row.get("maturity"):
            latest_event = str(row.get("maturity"))
        elif row.get("status") == "adopted":
            adopted_row = row
    if latest_event:
        return latest_event
    if adopted_row is None:
        return None
    maturity = adopted_row.get("maturity")
    if maturity in (MATURITY_PROBATIONARY, MATURITY_CORE):
        return str(maturity)
    # 旧账本兼容：缺 maturity 的 adopted 视为已 core（不误伤现存 adopted）
    return MATURITY_CORE


def skill_stats(name: str, ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    rows = _read_rows(_ledger_path(ledger_path))
    adopted = _adoption_rows(rows)
    row = adopted.get(name, {})
    negative_flips = int(row.get("negative_flips") or 0)
    heldout_passed = bool(row.get("heldout_passed", False))
    robust = False
    for r in rows:
        if str(r.get("name") or "") != name:
            continue
        if r.get("status") == "skill_maturity_stage" and r.get("stage") == "fast_wake":
            robust = bool(r.get("robust"))
        if r.get("status") == "skill_maturity":
            negative_flips = int(r.get("negative_flips", negative_flips) or 0)
            if "heldout_passed" in r:
                heldout_passed = bool(r.get("heldout_passed"))
    return {
        "name": name,
        "adopted": name in adopted,
        "maturity": skill_maturity(name, ledger_path),
        "negative_flips": negative_flips,
        "heldout_passed": heldout_passed,
        "robust": robust,
    }


def fast_wake(name: str, repeated_runs: int = 0, negative_flips: int = 0,
              heldout_passed: bool = False,
              ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    """fast wake：未出现 negative_flip 且重复运行稳健才可继续；否则保持/降级 probationary。"""
    robust = int(negative_flips or 0) == 0 and int(repeated_runs or 0) >= 2
    current = skill_maturity(name, ledger_path)
    if current == MATURITY_CORE and int(negative_flips or 0) > 0:
        new_maturity = MATURITY_PROBATIONARY
        reason = "negative_flip"
    else:
        new_maturity = MATURITY_PROBATIONARY
        reason = "robust" if robust else ("negative_flip" if int(negative_flips or 0) > 0
                                          else "insufficient_repeats")
    row = {
        "ts": time.time(), "name": name, "status": "skill_maturity_stage",
        "stage": "fast_wake", "maturity": new_maturity,
        "robust": robust, "repeated_runs": int(repeated_runs or 0),
        "negative_flips": int(negative_flips or 0),
        "heldout_passed": bool(heldout_passed), "reason": reason,
    }
    _append_row(_ledger_path(ledger_path), row)
    return {"name": name, "stage": "fast_wake", "robust": robust,
            "maturity": new_maturity, "reason": reason,
            "previous": current}


def slow_sleep(name: str, heldout_passed: bool = False,
               regression_passed: bool = False,
               ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    """slow sleep：只有 fast wake 稳健 + 留出集通过 + 回归集不退化才晋级 core。"""
    stats = skill_stats(name, ledger_path)
    robust = bool(stats.get("robust"))
    negative_flips = int(stats.get("negative_flips") or 0)
    if negative_flips > 0:
        new_maturity = MATURITY_PROBATIONARY
        reason = "negative_flip"
    elif robust and heldout_passed and regression_passed:
        new_maturity = MATURITY_CORE
        reason = "promoted"
    else:
        new_maturity = MATURITY_PROBATIONARY
        if not robust:
            reason = "fast_wake_not_robust"
        elif not heldout_passed:
            reason = "heldout_failed"
        else:
            reason = "regression_detected"
    row = {
        "ts": time.time(), "name": name, "status": "skill_maturity",
        "stage": "slow_sleep", "maturity": new_maturity,
        "negative_flips": negative_flips, "heldout_passed": bool(heldout_passed),
        "regression_passed": bool(regression_passed), "reason": reason,
    }
    _append_row(_ledger_path(ledger_path), row)
    return {"name": name, "stage": "slow_sleep", "maturity": new_maturity,
            "reason": reason, "heldout_passed": bool(heldout_passed),
            "regression_passed": bool(regression_passed)}


def record_negative_flip(name: str, count: int = 1,
                         ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    """负向翻转直接降级为 probationary（含已 core 的能力）。"""
    row = {
        "ts": time.time(), "name": name, "status": "skill_maturity",
        "stage": "negative_flip", "maturity": MATURITY_PROBATIONARY,
        "negative_flips": int(count or 1), "heldout_passed": False,
        "reason": "negative_flip",
    }
    _append_row(_ledger_path(ledger_path), row)
    return {"name": name, "maturity": MATURITY_PROBATIONARY,
            "negative_flips": int(count or 1), "reason": "negative_flip"}


def update_maturity(name: str, repeated_runs: int = 0, negative_flips: int = 0,
                    heldout_passed: bool = False, regression_passed: bool = False,
                    ledger_path: Optional[Path] = None) -> Dict[str, Any]:
    """组合接口：先跑 fast wake，再按结果跑 slow sleep。"""
    fast = fast_wake(name, repeated_runs=repeated_runs,
                     negative_flips=negative_flips,
                     heldout_passed=heldout_passed, ledger_path=ledger_path)
    if not fast["robust"]:
        row = {
            "ts": time.time(), "name": name, "status": "skill_maturity",
            "stage": "slow_sleep", "maturity": MATURITY_PROBATIONARY,
            "negative_flips": int(negative_flips or 0),
            "heldout_passed": bool(heldout_passed),
            "regression_passed": bool(regression_passed),
            "reason": fast["reason"],
        }
        _append_row(_ledger_path(ledger_path), row)
        return {"name": name, "maturity": MATURITY_PROBATIONARY,
                "reason": fast["reason"], "fast": fast}
    slow = slow_sleep(name, heldout_passed=heldout_passed,
                      regression_passed=regression_passed,
                      ledger_path=ledger_path)
    return {"name": name, "maturity": slow["maturity"],
            "reason": slow["reason"], "fast": fast, "slow": slow}


def list_skills(ledger_path: Optional[Path] = None) -> Dict[str, List[str]]:
    """列出当前 adopted 能力按成熟度分组（旧行缺字段归 core）。"""
    rows = _read_rows(_ledger_path(ledger_path))
    adopted = _adoption_rows(rows)
    out: Dict[str, List[str]] = {"core": [], "probationary": []}
    for name in sorted(adopted):
        mat = skill_maturity(name, ledger_path) or MATURITY_CORE
        out.setdefault(mat, []).append(name)
    return out


# ---------------------------------------------------------------------------
# 2) 证据门控记忆（EGM 最小实现）
# ---------------------------------------------------------------------------
def _empty_store() -> Dict[str, Any]:
    return {"version": 1, "evidence": {}, "accepted": {}, "candidates": {}}


def _load_store(store_path: Optional[Path] = None) -> Dict[str, Any]:
    data = _read_json(_store_path(store_path), _empty_store())
    if not isinstance(data, dict):
        return _empty_store()
    for key in ("evidence", "accepted", "candidates"):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


def add_evidence(name: str, evidence_id: str, passed: bool = True,
                 kind: str = "repeated_eval",
                 store_path: Optional[Path] = None) -> Dict[str, Any]:
    """记录一条独立证据（按 name + evidence_id 去重，重复 id 不重复计数）。"""
    store = _load_store(store_path)
    bucket = store["evidence"].setdefault(name, {})
    bucket[str(evidence_id)] = {
        "passed": bool(passed), "kind": str(kind), "ts": time.time(),
    }
    _atomic_write_json(_store_path(store_path), store)
    passed_ids = sorted(k for k, v in bucket.items()
                        if isinstance(v, dict) and v.get("passed"))
    return {"name": name, "evidence_id": str(evidence_id),
            "passed": bool(passed), "passed_evidence_count": len(passed_ids)}


def evidence_count(name: str, store_path: Optional[Path] = None) -> int:
    store = _load_store(store_path)
    bucket = store["evidence"].get(name) or {}
    return sum(1 for v in bucket.values()
               if isinstance(v, dict) and v.get("passed"))


def propose_memory(name: str, content: Any,
                   evidence_ids: Optional[List[str]] = None,
                   store_path: Optional[Path] = None) -> Dict[str, Any]:
    """证据门控写入：>=2 条独立 passed 证据才写入长期记忆，否则仅记候选。"""
    store = _load_store(store_path)
    bucket = store["evidence"].get(name) or {}
    if evidence_ids is not None:
        candidates = [str(e) for e in evidence_ids]
    else:
        candidates = list(bucket.keys())
    passed_ids = sorted({
        eid for eid in candidates
        if isinstance(bucket.get(eid), dict) and bucket[eid].get("passed")
    })
    record = {
        "name": name, "content": content, "evidence_ids": passed_ids,
        "evidence_count": len(passed_ids), "ts": time.time(),
    }
    if len(passed_ids) >= _EVIDENCE_MIN:
        record["status"] = "accepted"
        store["accepted"][name] = record
        store["candidates"].pop(name, None)
    else:
        record["status"] = "candidate"
        store["candidates"][name] = record
    _atomic_write_json(_store_path(store_path), store)
    return dict(record)


def write_skill_memory(name: str, content: Any,
                       evidence_ids: Optional[List[str]] = None,
                       store_path: Optional[Path] = None) -> Dict[str, Any]:
    """长期记忆写入口（与 propose_memory 同源门控）。"""
    return propose_memory(name, content, evidence_ids=evidence_ids,
                          store_path=store_path)


def memory_status(name: str, store_path: Optional[Path] = None) -> Optional[str]:
    store = _load_store(store_path)
    if name in store["accepted"]:
        return "accepted"
    if name in store["candidates"]:
        return "candidate"
    return None


def query_memory(name: Optional[str] = None,
                 store_path: Optional[Path] = None) -> Dict[str, Any]:
    """可查询接口：按能力查长期记忆/候选/证据计数，或列出全部。"""
    store = _load_store(store_path)
    if name is not None:
        accepted = store["accepted"].get(name)
        candidate = store["candidates"].get(name)
        entry = accepted or candidate
        return {
            "name": name,
            "status": "accepted" if accepted else ("candidate" if candidate else None),
            "memory": entry,
            "evidence_count": evidence_count(name, store_path),
        }
    return {
        "accepted": dict(store["accepted"]),
        "candidates": dict(store["candidates"]),
        "evidence_counts": {
            k: sum(1 for v in (store["evidence"].get(k) or {}).values()
                   if isinstance(v, dict) and v.get("passed"))
            for k in sorted(store["evidence"])
        },
    }


# ---------------------------------------------------------------------------
# 3) 环境指纹漂移重验证
# ---------------------------------------------------------------------------
def _hash_files(base: Path, suffix: str = ".py") -> str:
    digest = hashlib.sha256()
    count = 0
    if base.is_dir():
        for path in sorted(base.rglob(f"*{suffix}")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                rel = str(path.relative_to(base)).replace("\\", "/")
                data = path.read_bytes()
            except OSError:
                continue
            digest.update(rel.encode("utf-8"))
            digest.update(hashlib.sha256(data).digest())
            count += 1
    digest.update(("count=%d" % count).encode("utf-8"))
    return digest.hexdigest()


def _dependency_versions() -> Dict[str, str]:
    out: Dict[str, str] = {"python": sys.version.split()[0]}
    for pkg in _DEP_PACKAGES:
        try:
            out[pkg] = importlib.metadata.version(pkg)
        except Exception:  # noqa: BLE001
            out[pkg] = "absent"
    return out


def compute_environment_fingerprint(
    root: Optional[Path] = None,
    features_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """生成环境指纹：依赖版本 + 测试基线 hash + 目标接口（能力模块）签名 hash。"""
    base = Path(root) if root is not None else ROOT
    fdir = Path(features_dir) if features_dir is not None else FEATURES_DIR
    deps = _dependency_versions()
    test_hash = _hash_files(base / "tests" / "unit" / "auto_evolve")
    tests_evolved = _hash_files(base / "tests" / "unit" / "evolved_features")
    combined_test = hashlib.sha256(
        (test_hash + ":" + tests_evolved).encode("utf-8")).hexdigest()
    interface_hash = _hash_files(fdir, suffix=".py")
    payload = {
        "dependency_versions": deps,
        "test_baseline_hash": combined_test,
        "target_interface_hash": interface_hash,
    }
    overall = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    payload["overall"] = overall
    payload["generated_at"] = time.time()
    return payload


def save_fingerprint(fingerprint: Dict[str, Any],
                     path: Optional[Path] = None) -> Path:
    target = _fingerprint_path(path)
    _atomic_write_json(target, fingerprint)
    return target


def load_fingerprint(path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    data = _read_json(_fingerprint_path(path), None)
    return data if isinstance(data, dict) else None


def _default_acceptance_check(name: str, row: Dict[str, Any],
                              root: Path, features_dir: Path) -> Tuple[bool, str]:
    """默认重验证：优先用冻结契约 cases 跑实现自校验，其次跑已有验收 pytest；无测试则跳过。"""
    feat_file = features_dir / f"feat_{name}.py"
    cases = row.get("contract_cases")
    if isinstance(cases, dict) and isinstance(cases.get("cases"), list):
        cases = cases.get("cases")
    if isinstance(cases, list) and cases and feat_file.is_file():
        try:
            from .feature_foundry import _selfcheck_contract
            code = feat_file.read_text(encoding="utf-8")
            chk = _selfcheck_contract(name, code, cases)
            passed = int(chk.get("failed") or 0) == 0
            return passed, "contract_selfcheck" if passed else "contract_selfcheck_failed"
        except Exception as exc:  # noqa: BLE001
            return False, f"contract_selfcheck_exception: {str(exc)[:120]}"
    probe = root / f"test_foundry_probe_tmp_{name}.py"
    evolved_test = root / "tests" / "unit" / "evolved_features" / f"test_feat_{name}.py"
    for path in (probe, evolved_test):
        if path.is_file():
            try:
                from .feature_foundry import _run_pytest
                ok, _ = _run_pytest(path, timeout=60)
                return bool(ok), "pytest" if ok else "pytest_failed"
            except Exception as exc:  # noqa: BLE001
                return False, f"pytest_exception: {str(exc)[:120]}"
    return True, "no_acceptance_test_skipped"


def revalidate_on_drift(
    ledger_path: Optional[Path] = None,
    fingerprint_path: Optional[Path] = None,
    root: Optional[Path] = None,
    features_dir: Optional[Path] = None,
    run_test: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
    change_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """指纹变化时对现存 adopted 能力重跑验收：失败降级 probationary + 追加账本事件。"""
    base_root = Path(root) if root is not None else ROOT
    fdir = Path(features_dir) if features_dir is not None else FEATURES_DIR
    current = compute_environment_fingerprint(
        root=change_root if change_root is not None else base_root,
        features_dir=fdir)
    previous = load_fingerprint(fingerprint_path)
    if previous is None:
        save_fingerprint(current, fingerprint_path)
        return {"drift": False, "initialized": True, "demoted": [],
                "revalidated": [], "fingerprint": current}
    changed = [k for k in ("dependency_versions", "test_baseline_hash",
                           "target_interface_hash")
               if previous.get(k) != current.get(k)]
    if not changed and previous.get("overall") == current.get("overall"):
        return {"drift": False, "initialized": False, "demoted": [],
                "revalidated": [], "changed": [], "fingerprint": current}

    rows = _read_rows(_ledger_path(ledger_path))
    adopted = _adoption_rows(rows)
    revalidated: List[Dict[str, Any]] = []
    demoted: List[str] = []
    for name in sorted(adopted):
        row = adopted[name]
        if run_test is not None:
            passed = bool(run_test(name, row))
            detail = "custom_run_test" if passed else "custom_run_test_failed"
        else:
            passed, detail = _default_acceptance_check(name, row, base_root, fdir)
        if passed:
            maturity = skill_maturity(name, ledger_path) or MATURITY_CORE
        else:
            maturity = MATURITY_PROBATIONARY
            demoted.append(name)
            logger.warning("[SkillMemory] 漂移重验证失败已降级: %s (%s)", name, detail)
        event = {
            "ts": time.time(), "name": name, "status": "drift_revalidation",
            "passed": bool(passed), "maturity": maturity,
            "reason": detail, "changed": changed,
        }
        _append_row(_ledger_path(ledger_path), event)
        revalidated.append({"name": name, "passed": bool(passed),
                            "maturity": maturity, "reason": detail})
    save_fingerprint(current, fingerprint_path)
    return {
        "drift": True, "initialized": False, "changed": changed,
        "revalidated": revalidated, "demoted": demoted,
        "fingerprint": current, "previous": previous,
    }
