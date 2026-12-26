# -*- coding: utf-8 -*-
"""B2 组 benchmark：真外部任务（历史 bug 的 fail → pass）。

与 B 组的根本区别
----------------
B 组只度量"已采纳能力是否可用"（不涉及修复动作）。B2 组要度量的是
**真实修复能力**：给定仓库历史里一个真实 bug 的父提交代码 + 该 bug 修复提交
带来的测试，任务是从 fail 修复到 pass。

当前机器的约束
--------------
本 benchmark 运行时不具备"让模型改代码"的能力（不接 LLM、不接 coding agent）。
因此 B2 **只验证任务真实性**（父提交代码确实让该测试失败、修复提交代码确实让它通过），
不伪造任何"模型修复成功率"。summary 明确写
``BLOCKED: 需要 LLM 修复能力``。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from . import pyexe as _pyexe
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = REPO_ROOT / "runs" / "benchmark-b2.jsonl"

#: 3 个真实历史修复（均"修改/新增测试"，且父提交里该测试已存在或缺陷可复现）。
DEFAULT_TASKS: List[Dict[str, Any]] = [
    {
        "task_id": "B2-target-term-normalization",
        "commit": "83249e92",
        "sources": ["auto_evolve/engine/evo_state.py"],
        "test": "tests/unit/auto_evolve/test_target_terms_token_norm.py",
        "bug": "target-term snake_case pair normalization：真实数据归因 27 -> 32",
    },
    {
        "task_id": "B2-edit-contract-claimed-adopt",
        "commit": "0dae4e9b",
        "sources": ["auto_evolve/engine/edit_contract.py"],
        "test": "tests/unit/auto_evolve/test_edit_contract.py",
        "bug": "edit-contract claimed_adopt 计数口径错误（模型主张未被统计）",
    },
    {
        "task_id": "B2-watchdog-freshness-guard",
        "commit": "fb5297a5",
        "sources": ["rsi_watchdog.py"],
        "test": "tests/unit/auto_evolve/test_edit_contract.py",
        "bug": "watchdog freshness guard 未监听 edit_contract.py，改动不触发 reload",
    },
]


def _git(repo: Path, *args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def parent_of(repo: Path, commit: str) -> str:
    res = _git(repo, "rev-parse", f"{commit}^")
    if res.returncode != 0:
        raise RuntimeError(f"cannot resolve parent of {commit}: {res.stderr.strip()[:200]}")
    return res.stdout.strip()


def export_tree(repo: Path, rev: str, dest: Path) -> None:
    """把某个提交的完整跟踪树导出到 dest（不改工作树、不建 worktree）。"""
    dest.mkdir(parents=True, exist_ok=True)
    zip_path = dest.parent / f"{dest.name}.zip"
    res = _git(repo, "archive", "--format=zip", f"--output={zip_path}", rev)
    if res.returncode != 0:
        raise RuntimeError(f"git archive failed for {rev}: {res.stderr.strip()[:200]}")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(dest)
    try:
        zip_path.unlink()
    except OSError:
        pass


def write_file_version(repo: Path, rev: str, rel: str, dest: Path) -> bool:
    """把 rev 里 rel 的内容写到 dest/rel。返回是否成功。"""
    res = _git(repo, "show", f"{rev}:{rel}")
    if res.returncode != 0:
        return False
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(res.stdout, encoding="utf-8")
    return True


def parse_failed_nodes(output: str) -> List[str]:
    """从 pytest 输出里提取 FAILED/ERROR 节点 id（只认 pytest 自己的报告，不认自报）。"""
    nodes: List[str] = []
    for line in (output or "").splitlines():
        s = line.strip()
        for prefix in ("FAILED ", "ERROR "):
            if s.startswith(prefix):
                node = s[len(prefix):].split(" - ")[0].strip()
                if node and node not in nodes:
                    nodes.append(node)
    return nodes


def run_pytest(tree: Path, test_rel: str, timeout: int = 300) -> Dict[str, Any]:
    started = time.time()
    env = dict(**__import__("os").environ)
    env["PYTHONPATH"] = str(tree / "src") + __import__("os").pathsep + str(tree)
    failed_nodes: List[str] = []
    try:
        proc = subprocess.run(
            [_pyexe.python_with_pytest(), "-m", "pytest", test_rel, "-q", "-p", "no:cacheprovider"],
            cwd=str(tree),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        rc = int(proc.returncode)
        tail = (proc.stdout or "")[-300:]
        failed_nodes = parse_failed_nodes(proc.stdout or "")
    except subprocess.TimeoutExpired:
        rc, tail = 124, f"timeout after {timeout}s"
    except OSError as exc:
        rc, tail = 127, f"oserror: {exc}"
    return {
        "rc": rc,
        "passed": rc == 0,
        "elapsed_ms": int((time.time() - started) * 1000),
        "tail": tail,
        "stdout": (proc.stdout or ""),
        "failed_nodes": failed_nodes,
    }


def _diff_added_lines(old: str, new: str) -> int:
    import difflib

    if old == new:
        return 0
    added = 0
    for line in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm=""):
        if line.startswith("+") and not line.startswith("+++"):
            added += 1
    return added


def _attempt_repair(
    *,
    repo_root: Path,
    workdir: Path,
    task: Dict[str, Any],
    parent: str,
    before_tail: str,
    before_failed: Sequence[str],
    target_nodes: Sequence[str],
    max_attempts: int,
    runner,
    timeout: int,
    local_probe: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """在父提交代码上做 ≤max_attempts 次真实修复尝试，逐次记录证据。"""
    from . import repair as _repair

    primary = task["sources"][0]
    module_path = workdir / primary
    test_path = workdir / task["test"]
    test_text = test_path.read_text(encoding="utf-8", errors="replace") if test_path.is_file() else ""
    raw_failure = before_tail or ""
    if raw_failure:
        # 头部有 traceback（含 `file.py:NN in func`），尾部有 FAILED 列表；都保留
        failure_text = raw_failure[:2500] + "\n...\n" + raw_failure[-1200:]
    else:
        failure_text = "\n".join(before_failed)

    attempts: List[Dict[str, Any]] = []
    last_raw = ""
    last_reason = ""
    module_text_for_guess = (
        module_path.read_text(encoding="utf-8", errors="replace") if module_path.is_file() else ""
    )
    target_func = _repair.guess_function_from_failure(module_text_for_guess, failure_text, test_text)
    for attempt in range(1, max_attempts + 1):
        # 每次尝试都从父提交代码重新开始
        write_file_version(repo_root, parent, primary, workdir)
        base_text = module_path.read_text(encoding="utf-8", errors="replace")

        if attempt == 1:
            new_text, rule = _repair.heuristic_patch(base_text, test_text, module_name=primary)
            strategy, tokens, extra_error, extra_ms = "heuristic_no_llm", 0, "" if new_text else rule, 0
            stage = 0
            meta: Dict[str, Any] = {}
        else:
            if not local_probe.get("ok"):
                attempts.append(
                    {
                        "attempt": attempt,
                        "strategy": "local_llm",
                        "prompt_stage": attempt - 1,
                        "applied": False,
                        "files_changed": [],
                        "diff_lines": 0,
                        "pass": False,
                        "elapsed_ms": 0,
                        "cost": 0.0,
                        "tokens": 0,
                        "error": f"local_llm_unavailable: {local_probe.get('error')}",
                        "requires": local_probe.get("requires", ""),
                    }
                )
                break
            stage = attempt - 1
            if target_func:
                new_text, meta = _repair.llm_patch_function(
                    base_text,
                    target_func,
                    failure_text,
                    stage=stage,
                    prev_output=last_raw,
                    prev_reason=last_reason,
                    base_url=_repair.LOCAL_BASE_URL,
                    model=_repair.LOCAL_MODEL,
                    timeout=min(timeout, 120),
                )
                strategy = "local_llm_function"
            else:
                new_text, meta = _repair.llm_patch(
                    base_text,
                    failure_text,
                    stage=stage,
                    prev_output=last_raw,
                    prev_reason=last_reason,
                    base_url=_repair.LOCAL_BASE_URL,
                    model=_repair.LOCAL_MODEL,
                    timeout=min(timeout, 120),
                )
                strategy = "local_llm_file"
            tokens = int(meta.get("tokens") or 0)
            extra_error = str(meta.get("error") or "")
            extra_ms = int(meta.get("elapsed_ms") or 0)
            last_raw = str(meta.get("raw_output") or "")
            last_reason = str(meta.get("extract_reason") or extra_error or "")

        if not new_text:
            attempts.append(
                {
                    "attempt": attempt,
                    "strategy": strategy,
                    "prompt_stage": stage,
                    "target_function": target_func,
                    "applied": False,
                    "files_changed": [],
                    "diff_lines": 0,
                    "pass": False,
                    "elapsed_ms": extra_ms,
                    "cost": 0.0,
                    "tokens": tokens,
                    "error": extra_error or "no_patch_derived",
                    "extract_reason": str((meta or {}).get("extract_reason") or ""),
                    "raw_output_prefix": str((meta or {}).get("raw_output") or "")[:200],
                }
            )
            continue

        module_path.write_text(new_text, encoding="utf-8")
        res = runner(workdir, task["test"], timeout)
        # 目标判定只看"本任务的目标 node"（翻转集）。文件里可能还有与本任务无关的
        # 历史红灯（如 TestPromptWiring），用整文件 rc 会把它们算到本次修复头上。
        after_failed_nodes = set(res.get("failed_nodes") or [])
        targets = list(target_nodes) or list(before_failed)
        unresolved = [n for n in targets if n in after_failed_nodes]
        passed = bool(targets) and not unresolved
        attempts.append(
            {
                "attempt": attempt,
                "strategy": strategy,
                "prompt_stage": stage,
                    "target_function": target_func,
                "applied": True,
                "files_changed": [primary],
                "diff_lines": _diff_added_lines(base_text, new_text),
                "pass": passed,
                "target_nodes": targets,
                "unresolved_nodes": unresolved,
                "file_rc": int(res["rc"]),
                "elapsed_ms": int(res["elapsed_ms"]) + extra_ms,
                "cost": 0.0,
                "tokens": tokens,
                "error": "" if passed else (res.get("tail", "")[-200:] or "target_node_still_failing"),
                "rule": extra_error if strategy == "heuristic_no_llm" else "",
                "extract_reason": str(meta.get("extract_reason") or ""),
            }
        )
        if passed:
            break
        # 反馈式重试：下一次尝试看到的是"应用本补丁后的新失败"，而不是原始失败
        new_failure = res.get("stdout") or ""
        if new_failure:
            failure_text = new_failure[:2500] + "\n...\n" + new_failure[-1200:]
    return attempts


def run_one_task(
    task: Dict[str, Any],
    *,
    repo_root: Path = REPO_ROOT,
    timeout: int = 300,
    runner=run_pytest,
    max_attempts: int = 3,
    probe=None,
) -> Dict[str, Any]:
    """验证任务真实性并做真实修复尝试。"""
    commit = task["commit"]
    parent = parent_of(repo_root, commit)
    workdir = Path(tempfile.mkdtemp(prefix="bench_b2_"))
    try:
        export_tree(repo_root, commit, workdir)

        # BEFORE：把源码退回父提交（测试保持修复提交版本）
        for rel in task["sources"]:
            write_file_version(repo_root, parent, rel, workdir)
        before = runner(workdir, task["test"], timeout)

        # AFTER：源码回到修复提交
        for rel in task["sources"]:
            write_file_version(repo_root, commit, rel, workdir)
        after = runner(workdir, task["test"], timeout)

        before_failed = list(before.get("failed_nodes") or [])
        after_failed = list(after.get("failed_nodes") or [])
        flipped = [n for n in before_failed if n not in set(after_failed)]

        # REPAIR：在父提交代码上做真实修复尝试（尊重禁改清单：只改 temp 副本）
        local_probe = (probe or (lambda: {"ok": False, "error": "probe_not_run"}))()
        attempts: List[Dict[str, Any]] = []
        if before_failed:
            attempts = _attempt_repair(
                repo_root=repo_root,
                workdir=workdir,
                task=task,
                parent=parent,
                before_tail=before.get("stdout") or before.get("tail", ""),
                before_failed=before_failed,
                target_nodes=flipped,
                max_attempts=max_attempts,
                runner=runner,
                timeout=timeout,
                local_probe=local_probe,
            )
        repair_pass = any(a.get("pass") for a in attempts)

        return {
            "schema": "bench.b2.v1",
            "group": "B2",
            "task_id": task["task_id"],
            "commit": commit,
            "parent": parent[:12],
            "bug": task.get("bug", ""),
            "sources": list(task["sources"]),
            "test": task["test"],
            "before_rc": before["rc"],
            "before_passed": before["passed"],
            "after_rc": after["rc"],
            "after_passed": after["passed"],
            "before_tail": before.get("tail", ""),
            "after_tail": after.get("tail", ""),
            "before_failed_count": len(before_failed),
            "after_failed_count": len(after_failed),
            "flipped_nodes": flipped,
            "flipped_count": len(flipped),
            "task_valid": len(flipped) > 0,
            "repair_attempted": bool(attempts),
            "repair_attempts": attempts,
            "repair_pass": repair_pass,
            "local_llm_probe": local_probe,
            "elapsed_ms": before["elapsed_ms"] + after["elapsed_ms"] + sum(a.get("elapsed_ms", 0) for a in attempts),
            "cost": 0.0,
            "tokens": sum(int(a.get("tokens") or 0) for a in attempts),
        }
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run_group_b2(
    tasks: Sequence[Dict[str, Any]] = tuple(DEFAULT_TASKS),
    *,
    repo_root: Path = REPO_ROOT,
    timeout: int = 300,
    runner=run_pytest,
    max_attempts: int = 3,
    probe=None,
) -> List[Dict[str, Any]]:
    from . import repair as _repair

    local_probe = (probe or _repair.probe_local_endpoint)()
    rows: List[Dict[str, Any]] = [
        run_one_task(
            t,
            repo_root=repo_root,
            timeout=timeout,
            runner=runner,
            max_attempts=max_attempts,
            probe=lambda: local_probe,
        )
        for t in tasks
    ]
    n = len(rows)
    valid = sum(1 for r in rows if r["task_valid"])
    repair_attempted = sum(1 for r in rows if r.get("repair_attempted"))
    repair_passed = sum(1 for r in rows if r.get("repair_pass"))
    summary = {
        "schema": "bench.b2.v1",
        "group": "B2",
        "kind": "summary",
        "task_id": "__all__",
        "tasks": n,
        "tasks_valid": valid,
        "task_validity_rate": round(valid / n, 4) if n else None,
        "flipped_nodes_total": sum(int(r.get("flipped_count") or 0) for r in rows),
        "repair_attempted_tasks": repair_attempted,
        "repair_passed_tasks": repair_passed,
        "repair_success_rate": round(repair_passed / repair_attempted, 4) if repair_attempted else None,
        "repair_attempt_total": sum(len(r.get("repair_attempts") or []) for r in rows),
        "local_llm_probe": local_probe,
        "metric_scope": "task_validity_plus_repair",
        "elapsed_ms": sum(r["elapsed_ms"] for r in rows),
        "cost": 0.0,
        "tokens": sum(int(r.get("tokens") or 0) for r in rows),
        "verdict": "REPAIR_MEASURED" if repair_attempted else "BLOCKED",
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
    ap = argparse.ArgumentParser(description="B2 组 benchmark：历史 bug 的 fail -> pass 任务真实性")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--max-attempts", type=int, default=3)
    args = ap.parse_args(argv)

    rows = run_group_b2(timeout=args.timeout, max_attempts=args.max_attempts)
    out = write_jsonl(Path(args.out), rows)
    print(json.dumps(rows[-1], ensure_ascii=False))
    print(f"wrote {len(rows)} rows -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
