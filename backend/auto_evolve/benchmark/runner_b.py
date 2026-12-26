# -*- coding: utf-8 -*-
"""B 组 benchmark：自进化增益（foundry/RSI 采纳 开 vs 关）。

设计
----
同一批真实测试文件，跑两臂：
- ``baseline``：用 pytest 插件禁用 foundry 能力注册表（``get_feature`` 恒 None、
  ``call`` 抛 KeyError、``discover_features`` 返回空），模拟"没有自进化采纳"。
- ``treatment``：保持真实注册表。

两臂 **都不调用任何 LLM**：只跑 pytest 子进程，只认退出码。cost/tokens 恒为 0，
elapsed 为真实墙钟。

**口径**：summary 字段名为 ``capability_gain``（不是 ``delta``，也不是通用
pass@1 增益）。它只回答"已被 foundry 采纳的能力带来多少可测能力增量"，
baseline 臂是"关闭 foundry capability registry"的前 RSI 采纳状态。增益 = treatment pass@1 − baseline pass@1，并给 bootstrap 95% CI。

注意：不修改 ``rsi_loop.py`` / ``feature_*.py``；插件只写在临时目录。
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "runs" / "benchmark-b.jsonl"

#: 任务集：前 7 个依赖 foundry 能力注册表；后 2 个是不依赖 foundry 的对照组。
DEFAULT_TASKS: List[Dict[str, Any]] = [
    {"task_id": "B-feat-diff-intent", "file": "tests/unit/evolved_features/test_feat_diff_intent_synthesizer.py", "needs_foundry": True},
    {"task_id": "B-feat-patch-preflight", "file": "tests/unit/evolved_features/test_feat_patch_intent_preflight.py", "needs_foundry": True},
    {"task_id": "B-feat-failure-triage", "file": "tests/unit/evolved_features/test_feat_failure_signature_triage.py", "needs_foundry": True},
    {"task_id": "B-feat-intent-diversity", "file": "tests/unit/evolved_features/test_feat_intent_target_diversity_planner.py", "needs_foundry": True},
    {"task_id": "B-feat-neutral-escape", "file": "tests/unit/evolved_features/test_feat_fitness_neutral_escape_planner.py", "needs_foundry": True},
    {"task_id": "B-feat-evidence-auditor", "file": "tests/unit/evolved_features/test_feat_evidence_targetability_auditor.py", "needs_foundry": True},
    {"task_id": "B-feat-rejection-digest", "file": "tests/unit/evolved_features/test_feat_rejection_digest.py", "needs_foundry": True},
    {"task_id": "B-ctrl-diff-stats", "file": "tests/unit/auto_evolve/test_diff_stats.py", "needs_foundry": False},
    {"task_id": "B-ctrl-feature-archive", "file": "tests/unit/auto_evolve/test_feature_archive.py", "needs_foundry": False},
]

_PLUGIN_SRC = '''\
"""基准 B 实验臂插件：仅在 baseline 臂禁用 foundry 能力注册表。"""
import os


def pytest_configure(config):
    if os.environ.get("YZT_BENCH_ARM") != "baseline":
        return
    try:
        from auto_evolve.engine import feature_registry as fr
    except Exception:
        return
    fr.get_feature = lambda name: None
    fr.discover_features = lambda: {}
    def _call(name, *args, **kwargs):
        raise KeyError(f"foundry disabled for benchmark baseline: {name}")
    fr.call = _call
    fr.describe_features = lambda: []
'''


def _write_plugin(tmpdir: Path) -> Path:
    p = tmpdir / "bench_arm_plugin.py"
    p.write_text(_PLUGIN_SRC, encoding="utf-8")
    return p


def run_one(
    test_file: Path,
    *,
    arm: str,
    repo_root: Path,
    plugin_dir: Optional[Path],
    timeout: int = 180,
) -> Dict[str, Any]:
    """跑单个测试文件；只认 pytest 退出码。"""
    env = os.environ.copy()
    env["YZT_BENCH_ARM"] = arm
    parts = [str(repo_root)]
    if plugin_dir is not None:
        parts.insert(0, str(plugin_dir))
    env["PYTHONPATH"] = os.pathsep.join(parts)

    cmd = [sys.executable, "-m", "pytest", str(test_file), "-q", "-p", "no:cacheprovider"]
    if plugin_dir is not None:
        cmd += ["-p", "bench_arm_plugin"]

    started = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(plugin_dir or repo_root),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        rc = int(proc.returncode)
        tail = (proc.stdout or "")[-400:]
    except subprocess.TimeoutExpired:
        rc, tail = 124, f"timeout after {timeout}s"
    except OSError as exc:
        rc, tail = 127, f"oserror: {exc}"
    return {
        "rc": rc,
        "passed": rc == 0,
        "elapsed_ms": int((time.time() - started) * 1000),
        "tail": tail,
    }


def bootstrap_ci(
    deltas: Sequence[float],
    *,
    seed: int = 20261225,
    iterations: int = 2000,
) -> Tuple[Optional[float], Optional[float]]:
    """对逐题差值做 bootstrap，返回 95% 置信区间。样本 <2 时返回 (None, None)。"""
    n = len(deltas)
    if n < 2:
        return None, None
    rng = random.Random(seed)
    means: List[float] = []
    for _ in range(iterations):
        sample = [deltas[rng.randrange(n)] for _ in range(n)]
        means.append(sum(sample) / n)
    means.sort()
    lo = means[int(0.025 * (iterations - 1))]
    hi = means[int(0.975 * (iterations - 1))]
    return round(lo, 4), round(hi, 4)


def run_group_b(
    tasks: Sequence[Dict[str, Any]],
    *,
    repo_root: Path = REPO_ROOT,
    seed: int = 20261225,
    timeout: int = 180,
    runner=run_one,
) -> List[Dict[str, Any]]:
    ordered = list(tasks)
    random.Random(seed).shuffle(ordered)

    rows: List[Dict[str, Any]] = []
    plugin_dir_obj = tempfile.mkdtemp(prefix="bench_b_plugin_")
    plugin_dir = Path(plugin_dir_obj)
    _write_plugin(plugin_dir)

    per_task: Dict[str, Dict[str, bool]] = {}
    try:
        for arm in ("baseline", "treatment"):
            for task in ordered:
                tf = repo_root / str(task["file"])
                res = runner(
                    tf,
                    arm=arm,
                    repo_root=repo_root,
                    plugin_dir=plugin_dir,
                    timeout=timeout,
                )
                row = {
                    "schema": "bench.b.v1",
                    "group": "B",
                    "arm": arm,
                    "task_id": task["task_id"],
                    "needs_foundry": bool(task.get("needs_foundry")),
                    "file": str(task["file"]),
                    "pass": bool(res["passed"]),
                    "cost": 0.0,
                    "tokens": 0,
                    "elapsed_ms": int(res["elapsed_ms"]),
                    "rc": int(res["rc"]),
                    "seed": seed,
                }
                rows.append(row)
                per_task.setdefault(task["task_id"], {})[arm] = bool(res["passed"])
    finally:
        for p in plugin_dir.glob("*"):
            try:
                p.unlink()
            except OSError:
                pass
        try:
            plugin_dir.rmdir()
        except OSError:
            pass

    def _rate(arm: str) -> Optional[float]:
        arm_rows = [r for r in rows if r["arm"] == arm]
        if not arm_rows:
            return None
        return sum(1 for r in arm_rows if r["pass"]) / len(arm_rows)

    deltas = [
        (1.0 if v.get("treatment") else 0.0) - (1.0 if v.get("baseline") else 0.0)
        for v in per_task.values()
        if "treatment" in v and "baseline" in v
    ]
    ci_low, ci_high = bootstrap_ci(deltas, seed=seed)
    capability_gain = sum(deltas) / len(deltas) if deltas else None

    base_rate = _rate("baseline")
    treat_rate = _rate("treatment")
    if capability_gain is None:
        verdict = "INVALID"
    elif capability_gain > 0:
        verdict = "CAPABILITY_GAIN"
    elif capability_gain < 0:
        verdict = "CAPABILITY_REGRESSION"
    else:
        verdict = "NEUTRAL"

    summary = {
        "schema": "bench.b.v1",
        "group": "B",
        "kind": "summary",
        "arm": "summary",
        "task_id": "__all__",
        "seed": seed,
        "pass_at_1_baseline": base_rate,
        "pass_at_1_treatment": treat_rate,
        "capability_gain": round(capability_gain, 4) if capability_gain is not None else None,
        "ci95_low": ci_low,
        "ci95_high": ci_high,
        "bootstrap_iterations": 2000,
        "tasks": len(per_task),
        "cost": 0.0,
        "tokens": 0,
        "elapsed_ms": sum(r["elapsed_ms"] for r in rows),
        "metric_scope": "capability_gain_only",
        "baseline_definition": "foundry capability registry disabled (pre-RSI-adoption state)",
        "not_general_pass_at_1_gain": True,
        "verdict": verdict,
    }
    return rows + [summary]


def write_jsonl(path: Path, rows: Sequence[Dict[str, Any]]) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="B 组 benchmark：自进化增益")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--seed", type=int, default=20261225)
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args(argv)

    rows = run_group_b(DEFAULT_TASKS, seed=args.seed, timeout=args.timeout)
    out = write_jsonl(Path(args.out), rows)
    print(json.dumps(rows[-1], ensure_ascii=False))
    print(f"wrote {len(rows)} rows -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
