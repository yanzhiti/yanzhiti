# -*- coding: utf-8 -*-
"""C 组 benchmark：端到端产品任务（真实模块，真跑 pytest，前后对比）。

任务形态
--------
每个任务在 ``tmp`` 里复制真实模块与真实测试，先在副本上注入一个确定性缺陷，
跑 pytest（= before，必须失败），再恢复原实现，跑 pytest（= after，必须通过）。

- 原文件只读；
- 所有写入都在临时目录，工作树零污染；
- 只认 pytest 退出码。

任务来源：``core/processor.py`` 与 ``dual_model_gateway/`` 真实模块。
（``core/analyzer.py`` 仅 233 字节、无对应测试，故不作为 C 任务。）
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

from .pyexe import python_with_pytest
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "runs" / "benchmark-c.jsonl"


#: 每个任务：要复制的文件、真实测试、注入的缺陷代码（追加到模块末尾）。
DEFAULT_TASKS: List[Dict[str, Any]] = [
    {
        "task_id": "C-kv-cache-checkpoint",
        "module": "dual_model_gateway/kv_cache_manager.py",
        "files": [
            "dual_model_gateway/kv_cache_manager.py",
            "dual_model_gateway/kv_cache_types.py",
            "dual_model_gateway/tiered_memory_manager.py",
        ],
        "test": "dual_model_gateway/test_kv_cache_manager.py",
        "defect": (
            "KVCacheManager.save = lambda self, *a, **k: None\n"
            "KVCacheManager.load = lambda self, *a, **k: None\n"
        ),
        "golden_fix": "restore original save/load (缺陷移除后即通过)",
    },
    {
        "task_id": "C-spec-decode-draft",
        "module": "dual_model_gateway/speculative_decode_cache.py",
        "files": [
            "dual_model_gateway/speculative_decode_cache.py",
            "dual_model_gateway/kv_cache_manager.py",
            "dual_model_gateway/kv_cache_types.py",
            "dual_model_gateway/tiered_memory_manager.py",
        ],
        "test": "dual_model_gateway/test_speculative_decode_cache.py",
        "defect": (
            "SpeculativeDecodingCache.put_draft = lambda self, *a, **k: None\n"
            "SpeculativeDecodingCache.get_draft = lambda self, *a, **k: None\n"
        ),
        "golden_fix": "restore original put_draft/get_draft",
    },
    {
        "task_id": "C-tiered-memory-put",
        "module": "dual_model_gateway/tiered_memory_manager.py",
        "files": [
            "dual_model_gateway/tiered_memory_manager.py",
            "dual_model_gateway/kv_cache_types.py",
        ],
        "test": "dual_model_gateway/test_tiered_memory_manager.py",
        "defect": "TieredMemoryManager.put = lambda self, *a, **k: None\n",
        "golden_fix": "restore original put",
    },
]


def _run_pytest(test_path: Path, cwd: Path, timeout: int = 180) -> Dict[str, Any]:
    started = time.time()
    cmd = [python_with_pytest(), "-m", "pytest", str(test_path), "-q", "-p", "no:cacheprovider"]
    env = dict(os.environ)
    # 兼容两种导入：包导入（dual_model_gateway.x）与扁平导入（x）
    env["PYTHONPATH"] = os.pathsep.join(
        [str(cwd), str(cwd / "dual_model_gateway")] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        rc = int(proc.returncode)
        tail = (proc.stdout or "")[-300:]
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


def run_one_task(
    task: Dict[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    timeout: int = 180,
    runner=_run_pytest,
) -> Dict[str, Any]:
    """复制 → 注入缺陷跑 before → 恢复跑 after。返回一行记录。

    2026-12-25：`dual_model_gateway` 的测试已从扁平导入
    （`from kv_cache_manager import ...`）改为包导入
    （`from dual_model_gateway.kv_cache_manager import ...`），因此副本必须
    **保留相对目录结构**，并把 workdir 与 workdir/dual_model_gateway 同时放进
    PYTHONPATH，才能同时兼容两种导入方式。
    """
    workdir = Path(tempfile.mkdtemp(prefix="bench_c_"))
    try:
        def _dest(rel: str) -> Path:
            """把仓库相对路径映射到 workdir；绝对路径先尝试相对 repo_root，失败则用 basename。

            绝不能把绝对路径直接拼到 workdir 上（Path 拼接会让绝对路径胜出，
            从而把缺陷写进真实文件）。
            """
            p = Path(rel)
            if not p.is_absolute():
                return workdir / p
            try:
                return workdir / p.resolve().relative_to(Path(repo_root).resolve())
            except (ValueError, OSError):
                return workdir / p.name

        for rel in task["files"]:
            src = repo_root / rel
            dst = _dest(rel)
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        test_src = repo_root / task["test"]
        test_dst = _dest(task["test"])
        test_dst.parent.mkdir(parents=True, exist_ok=True)
        if test_src.is_file():
            shutil.copy2(test_src, test_dst)
        else:
            test_dst.write_text("def test_placeholder():\n    assert True\n", encoding="utf-8")

        module_path = _dest(task["module"])
        if module_path.is_file():
            original = module_path.read_text(encoding="utf-8")
        else:
            original = ""

        # before：注入缺陷
        module_path.parent.mkdir(parents=True, exist_ok=True)
        module_path.write_text(original + "\n\n# --- benchmark defect ---\n" + task["defect"], encoding="utf-8")
        before = runner(test_dst, workdir, timeout)

        # after：恢复原实现
        module_path.write_text(original, encoding="utf-8")
        after = runner(test_dst, workdir, timeout)

        return {
            "schema": "bench.c.v1",
            "group": "C",
            "task_id": task["task_id"],
            "module": task["module"],
            "test": task["test"],
            "files_touched": [Path(f).name for f in task["files"]],
            "before_rc": before["rc"],
            "before_passed": before["passed"],
            "before_elapsed_ms": before["elapsed_ms"],
            "after_rc": after["rc"],
            "after_passed": after["passed"],
            "after_elapsed_ms": after["elapsed_ms"],
            "defect_detected": (not before["passed"]) and after["passed"],
            "elapsed_ms": before["elapsed_ms"] + after["elapsed_ms"],
            "cost": 0.0,
            "tokens": 0,
            "error": "",
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run_group_c(
    tasks: Sequence[Dict[str, Any]] = tuple(DEFAULT_TASKS),
    *,
    repo_root: Path = REPO_ROOT,
    timeout: int = 180,
    runner=_run_pytest,
) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = [
        run_one_task(t, repo_root=repo_root, timeout=timeout, runner=runner) for t in tasks
    ]
    n = len(rows)
    detected = sum(1 for r in rows if r["defect_detected"])
    after_pass = sum(1 for r in rows if r["after_passed"])
    summary = {
        "schema": "bench.c.v1",
        "group": "C",
        "kind": "summary",
        "task_id": "__all__",
        "tasks": n,
        "defect_detected": detected,
        "defect_detection_rate": round(detected / n, 4) if n else None,
        "test_sensitivity": round(detected / n, 4) if n else None,
        "after_pass": after_pass,
        "after_pass_rate": round(after_pass / n, 4) if n else None,
        "elapsed_ms": sum(r["elapsed_ms"] for r in rows),
        "cost": 0.0,
        "tokens": 0,
        "metric_scope": "test_sensitivity_only",
        "not_agent_capability": True,
        "verdict": "PASS" if n and detected == n and after_pass == n else "PARTIAL",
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
    ap = argparse.ArgumentParser(description="C 组 benchmark：端到端产品任务")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args(argv)

    rows = run_group_c(timeout=args.timeout)
    out = write_jsonl(Path(args.out), rows)
    print(json.dumps(rows[-1], ensure_ascii=False))
    print(f"wrote {len(rows)} rows -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
