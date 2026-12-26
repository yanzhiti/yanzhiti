# -*- coding: utf-8 -*-
"""A 组 benchmark runner（第一切片）。

做什么
------
1. 读 ``datasets/group_a_tasks.jsonl``（真实 foundry 账本条目 + 真实产品模块回归任务）。
2. 只读 ``auto_evolve/engine/data/feature_foundry.jsonl``，按"同名取最新一行"算出 adopted / rejected。
3. 用生产 grep（``call("<name>"`` / ``get_feature("<name>"``）判断 adopted 是否真被接线，
   **不调用** ``feature_foundry.check_wiring``（那会写账本）。
4. 对 adopted / regression 任务真跑 pytest 子进程，只认退出码，不认任何自报。
5. 逐条 + 汇总写 jsonl。

硬约束
------
- 不导入 ``feature_foundry`` / ``feature_archive`` / ``feature_proposal``。
- 不写账本、不改档案、不碰 ``data/`` 下任何真实文件。
- 所有路径可被 CLI 覆盖，测试一律用临时 jsonl。
"""

from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from . import metrics as _metrics
from .pyexe import python_with_pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_TASKS = Path(__file__).resolve().parent / "datasets" / "group_a_tasks.jsonl"
DEFAULT_LEDGER = REPO_ROOT / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
DEFAULT_OUT = REPO_ROOT / "runs" / "benchmark-a.jsonl"

# 生产 grep 的排除目录：features/ 是能力本体；benchmark/ 是跑批器自身（含 needle 字面量）；
# tests/ 与 __pycache__ 不算生产。
_WIRED_SKIP_PARTS = ("features", "benchmark", "tests", "__pycache__", "_quarantine")


# --------------------------------------------------------------------------- I/O


def load_tasks(path: Path) -> List[Dict[str, Any]]:
    """读任务集 jsonl；跳过空行与坏行，保持文件顺序。"""
    tasks: List[Dict[str, Any]] = []
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("task_id"):
            tasks.append(obj)
    return tasks


def read_ledger(path: Path) -> List[Dict[str, Any]]:
    """只读账本。坏行忽略，绝不改写。"""
    p = Path(path)
    if not p.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def latest_status(ledger_rows: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """兼容旧名：返回"同名取最后一行"的映射（仅用于排障）。"""
    out: Dict[str, Dict[str, Any]] = {}
    for row in ledger_rows:
        name = row.get("name")
        if name:
            out[str(name)] = row
    return out


def capability_status(
    ledger_rows: Iterable[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """按账本推导每个能力的**终态**。

    账本 append-only，但 adopted 之后还会追加 ``wiring``/``wiring_task_expired``
    等观测行，这些行不带 ``status=adopted``。因此不能简单取最后一行，
    否则 6 个 adopted 会被 111 条 ``wiring_task_expired`` 覆盖成"未采用"。

    规则（按行序）：
    - 取最后一次 ``adopted`` 与最后一次 ``rejected`` 的位置；
    - 若 adopted 晚于 rejected（或没有 rejected）→ adopted；
    - 否则 → rejected；
    - 都没有 → 用最后一行状态（seeded / swept 等）。
    返回 ``{name: {"status", "row", "adopted_row", "wired_last"}}``。
    """
    adopted_idx: Dict[str, int] = {}
    rejected_idx: Dict[str, int] = {}
    adopted_row: Dict[str, Dict[str, Any]] = {}
    rejected_row: Dict[str, Dict[str, Any]] = {}
    last_row: Dict[str, Dict[str, Any]] = {}
    wired_last: Dict[str, Any] = {}

    for idx, row in enumerate(ledger_rows):
        name = row.get("name")
        if not name:
            continue
        name = str(name)
        status = row.get("status")
        last_row[name] = row
        if status == "adopted":
            adopted_idx[name] = idx
            adopted_row[name] = row
        elif status == "rejected":
            rejected_idx[name] = idx
            rejected_row[name] = row
        if isinstance(row.get("wired"), bool):
            wired_last[name] = row["wired"]

    out: Dict[str, Dict[str, Any]] = {}
    for name in set(last_row) | set(adopted_row) | set(rejected_row):
        a_i = adopted_idx.get(name)
        r_i = rejected_idx.get(name)
        if a_i is not None and (r_i is None or a_i > r_i):
            status, row = "adopted", adopted_row[name]
        elif r_i is not None:
            status, row = "rejected", rejected_row[name]
        else:
            row = last_row[name]
            status = row.get("status")
        out[name] = {
            "status": status,
            "row": row,
            "adopted_row": adopted_row.get(name),
            "wired_last": wired_last.get(name),
        }
    return out


#: 账本里被判为"终态 rejected"的能力也不会被 A 组丢掉（用于 adoption_rate 分母）
_DYNAMIC_KINDS = {"adopted": "ledger_adoption", "rejected": "ledger_rejection"}


def build_dynamic_tasks(
    ledger_rows: Iterable[Dict[str, Any]],
    *,
    include_regressions: bool = True,
) -> List[Dict[str, Any]]:
    """按账本当前状态生成 A 组任务集（不再依赖 24 条固定清单）。

    - adopted 集合 = 账本里所有**终态** adopted 的能力（与 ``scripts/foundry_health.py``
      的 ``_wired_summary`` 同一集合：所有 ``status=adopted`` 的 name）；
    - rejected 集合同理，用于 adoption_rate 分母；
    - ``wired`` 取账本最后一次 ``status=wiring`` 行的 ``wired``（与 foundry_health 一致）；
    - ``domain`` 取 adopted 行 spec.domain，缺省空串；
    - 末尾可追加固定产品模块回归任务（``module_regression``，不影响 adopted/wired 计数）。
    """
    caps = capability_status(ledger_rows)
    tasks: List[Dict[str, Any]] = []
    idx = 0
    for name in sorted(caps):
        entry = caps[name]
        status = entry.get("status")
        kind = _DYNAMIC_KINDS.get(str(status))
        if not kind:
            continue
        adopted_row = entry.get("adopted_row") or {}
        spec = adopted_row.get("spec") if isinstance(adopted_row.get("spec"), dict) else {}
        idx += 1
        tasks.append({
            "task_id": f"A-DYN-{idx:03d}",
            "kind": kind,
            "feature": name,
            "expected_status": status,
            "round": adopted_row.get("round"),
            "domain": str((spec or {}).get("domain") or ""),
            "source": "dynamic:feature_foundry.jsonl",
        })

    if include_regressions:
        for task in load_tasks(DEFAULT_TASKS):
            if task.get("kind") == "module_regression":
                tasks.append(dict(task))
    return tasks


# ------------------------------------------------------------------- wired grep


def wired_call_site(name: str, repo_root: Path = REPO_ROOT) -> str:
    """生产源码里对该能力的第一个真实调用点（只读 grep）；无命中返回空串。

    2026-12-25：除 ``auto_evolve/`` 外也扫 ``dual_model_gateway/`` 与 ``src/``——
    像 ``gateway_fallback_decision_planner`` 的真实消费点在
    ``dual_model_gateway/gateway.py``，只扫 auto_evolve 会误报"无调用点"。
    """
    if not name:
        return ""
    needles = (
        f'call("{name}"',
        f"call('{name}'",
        f'get_feature("{name}"',
        f"get_feature('{name}'",
    )
    root = Path(repo_root)
    skip = tuple(_WIRED_SKIP_PARTS) + ("tests",)
    for sub in ("auto_evolve", "dual_model_gateway", "src", "core"):
        base = root / sub
        if not base.is_dir():
            continue
        for path in base.rglob("*.py"):
            if any(part in skip for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if any(needle in text for needle in needles):
                try:
                    return str(path.relative_to(root)).replace("\\", "/")
                except ValueError:
                    return str(path)
    return ""


def wired_feature(name: str, repo_root: Path = REPO_ROOT) -> bool:
    """生产源码里是否有对该能力的真实调用（只读 grep）。"""
    return bool(wired_call_site(name, repo_root))


# ----------------------------------------------------------------- pytest 真跑


def resolve_test_path(task: Dict[str, Any], repo_root: Path) -> Optional[Path]:
    """定位任务对应的真实测试文件。

    账本里记的 ``tests/unit/auto_evolve/evolved_features/...`` 可能已迁移，
    所以按"任务显式 real_test → 账本 files → 约定路径"依次尝试，全部缺失返回 None。
    """
    root = Path(repo_root)
    candidates: List[str] = []
    rt = task.get("real_test")
    if isinstance(rt, str) and rt.strip():
        candidates.append(rt.replace("\\", "/"))

    feature = str(task.get("feature") or "")
    if feature:
        candidates.append(f"tests/unit/evolved_features/test_feat_{feature}.py")

    tl = task.get("_ledger_row") or {}
    for rel in tl.get("files") or []:
        rel_norm = str(rel).replace("\\", "/")
        if "test_feat_" in rel_norm or "/test_" in rel_norm:
            candidates.append(rel_norm)

    for rel in candidates:
        p = root / rel
        if p.is_file():
            return p
    return None


def run_pytest_once(
    test_path: Path,
    repo_root: Path = REPO_ROOT,
    timeout: int = 120,
) -> Dict[str, Any]:
    """真跑 pytest，只认退出码。返回 rc / passed / 耗时 / 输出尾部。"""
    started = time.time()
    cmd = [
        python_with_pytest(),
        "-m",
        "pytest",
        str(test_path),
        "-q",
        "-p",
        "no:cacheprovider",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        rc = int(proc.returncode)
        tail = (proc.stdout or "")[-800:] + (proc.stderr or "")[-400:]
        # 复现性：pytest 尾巴里的 "in 0.52s" 是时间，抹掉才能逐字节比对
        tail = re.sub(r"\bin \d+(?:\.\d+)?s\b", "in <time>s", tail)
    except subprocess.TimeoutExpired:
        rc = 124
        tail = f"timeout after {timeout}s"
    except OSError as exc:  # 解释器/文件不可用
        rc = 127
        tail = f"oserror: {exc}"
    took_ms = int((time.time() - started) * 1000)
    return {
        "test_rc": rc,
        "test_passed": rc == 0,
        "test_took_ms": took_ms,
        "test_output_tail": tail,
    }


# --------------------------------------------------------------------- 主流程


def _task_row(
    task: Dict[str, Any],
    *,
    ledger_map: Dict[str, Dict[str, Any]],
    repo_root: Path,
    run_tests: bool,
    pytest_runner,
    timeout: int,
) -> Dict[str, Any]:
    task_id = str(task.get("task_id"))
    kind = str(task.get("kind") or "")
    feature = str(task.get("feature") or "")
    expected = task.get("expected_status")

    row: Dict[str, Any] = {
        "schema": "bench.a.v1",
        "task_id": task_id,
        "kind": kind,
        "feature": feature,
        "expected_status": expected,
        "actual_status": None,
        "wired": None,
        "recorded_fitness_verdict": None,
        "test_path": None,
        "test_rc": None,
        "test_passed": None,
        "took_ms": 0,
        "error": "",
        # 2026-12-25 口径对齐：动态条目带 round / domain / call_site
        "round": task.get("round"),
        "domain": task.get("domain"),
        "call_site": "",
    }
    started = time.time()

    if kind.startswith("ledger_"):
        led = ledger_map.get(feature)
        if led is None:
            row["error"] = "ledger_name_not_found"
        else:
            row["actual_status"] = led.get("status")
            adopted_row = led.get("adopted_row") or {}
            fit = adopted_row.get("fitness") or {}
            if isinstance(fit, dict):
                row["recorded_fitness_verdict"] = fit.get("verdict")
            if led.get("status") == "adopted":
                # wired 主口径与 foundry_health 一致：账本最后一次 wiring 行的 wired
                # call_site 是 live grep 证据，仅记录不参与计数
                row["wired"] = bool(led.get("wired_last"))
                row["call_site"] = wired_call_site(feature, repo_root)

    if kind in ("ledger_adoption", "module_regression"):
        test_path = resolve_test_path(task, repo_root)
        if test_path is None:
            row["error"] = row["error"] or "test_not_found"
        elif run_tests:
            row["test_path"] = str(test_path)
            res = pytest_runner(test_path, repo_root, timeout)
            row.update(res)
        else:
            row["test_path"] = str(test_path)

    row["took_ms"] = int((time.time() - started) * 1000)
    return row


def run_group_a(
    tasks: Sequence[Dict[str, Any]],
    *,
    ledger_path: Path = DEFAULT_LEDGER,
    repo_root: Path = REPO_ROOT,
    seed: int = 20261225,
    timeout: int = 120,
    run_tests: bool = True,
    pytest_runner=run_pytest_once,
) -> List[Dict[str, Any]]:
    """跑 A 组。返回 [逐条记录..., 汇总行]。顺序由 seed 决定，可复现。"""
    ordered = list(tasks)
    random.Random(seed).shuffle(ordered)

    ledger_map = capability_status(read_ledger(ledger_path))
    rows: List[Dict[str, Any]] = []
    for task in ordered:
        rows.append(
            _task_row(
                task,
                ledger_map=ledger_map,
                repo_root=repo_root,
                run_tests=run_tests,
                pytest_runner=pytest_runner,
                timeout=timeout,
            )
        )

    summary_metrics = _metrics.compute_group_a_metrics(rows)
    summary = {
        "schema": "bench.a.v1",
        "kind": "summary",
        "task_id": "__all__",
        "seed": seed,
        "ledger_path": str(ledger_path),
        **summary_metrics,
        "verdict": _metrics.verdict_for(summary_metrics),
    }
    return rows + [summary]


def write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return out


def _git_state() -> Dict[str, Any]:
    """记录 git commit 与是否有未提交改动（复现性必需）。"""
    import subprocess as _sp

    def _run(*args: str) -> str:
        try:
            res = _sp.run(
                ["git", "-C", str(REPO_ROOT), *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            return (res.stdout or "").strip()
        except (OSError, _sp.SubprocessError):
            return ""

    commit = _run("rev-parse", "HEAD")
    status = _run("status", "--porcelain")
    return {"git_commit": commit, "dirty": bool(status), "dirty_files": len(status.splitlines())}


def build_meta(seed: int, groups: Sequence[str]) -> Dict[str, Any]:
    """输出文件首行：commit / python / os / 命令 / 起始时间。"""
    import platform

    meta: Dict[str, Any] = {
        "kind": "meta",
        "schema": "bench.all.v1",
        "seed": seed,
        "groups": list(groups),
        "python": platform.python_version(),
        "os": platform.platform(),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cmd": " ".join(sys.argv),
    }
    meta.update(_git_state())
    return meta


#: 子进程运行其它组：模块名 → (是否支持 --seed, 是否需要 --max-attempts)
_SUB_GROUPS = {
    "B": ("auto_evolve.benchmark.runner_b", True),
    "B2": ("auto_evolve.benchmark.runner_b2", False),
    "C": ("auto_evolve.benchmark.runner_c", False),
}


def _run_sub_group(
    group: str,
    out_path: Path,
    *,
    seed: int,
    timeout: int,
) -> List[Dict[str, Any]]:
    """在独立子进程里跑一组，失败只影响本组。"""
    import subprocess as _sp

    module, supports_seed = _SUB_GROUPS[group]
    tmp = out_path.parent / f".{out_path.name}.{group.lower()}.jsonl"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        python_with_pytest(), "-m", module,
        "--out", str(tmp),
        # 每组内部自己的 pytest 超时；这里给一个足够大的外部上限
        "--timeout", str(max(120, min(timeout, 900))),
    ]
    if supports_seed:
        cmd += ["--seed", str(seed)]
    started = time.time()
    try:
        res = _sp.run(
            cmd, cwd=str(REPO_ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout + 600,
        )
        rc = int(res.returncode)
        err = (res.stderr or "")[-500:]
    except _sp.TimeoutExpired:
        rc, err = 124, f"timeout after {timeout + 600}s"
    except OSError as exc:
        rc, err = 127, f"OSError: {exc}"

    rows: List[Dict[str, Any]] = []
    if tmp.is_file():
        rows = read_ledger(tmp)  # 同构：逐行 JSON
        try:
            tmp.unlink()
        except OSError:
            pass
    rows = [r for r in rows if isinstance(r, dict)]
    if rc != 0 and not rows:
        rows = [{
            "schema": "bench.all.v1",
            "kind": "group_error",
            "group": group,
            "error": err or f"exit {rc}",
            "elapsed_ms": int((time.time() - started) * 1000),
        }]
    return rows


def _pick_summary(rows: Sequence[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    for row in reversed(list(rows)):
        if row.get("kind") == "summary" or row.get("kind") == "summary_all":
            return row
    return None


def run_group_all(
    out_path: Path,
    *,
    seed: int = 20261225,
    timeout: int = 300,
    include_b2: bool = False,
    skip_tests: bool = False,
) -> List[Dict[str, Any]]:
    """一次跑 A（+ B、C，可选 B2），失败按组隔离。"""
    groups = ["A", "B"] + (["B2"] if include_b2 else []) + ["C"]
    started = time.time()
    rows: List[Dict[str, Any]] = [build_meta(seed, groups)]
    summaries: Dict[str, Dict[str, Any]] = {}
    errors: Dict[str, str] = {}

    # A：进程内（本来就是纯函数 + 子进程 pytest）
    try:
        tasks = build_dynamic_tasks(read_ledger(DEFAULT_LEDGER))
        a_rows = run_group_a(
            tasks, ledger_path=DEFAULT_LEDGER, repo_root=REPO_ROOT,
            seed=seed, timeout=timeout, run_tests=not skip_tests,
        )
        rows.extend(a_rows)
        summary = _pick_summary(a_rows)
        if summary:
            summaries["A"] = summary
    except Exception as exc:  # noqa: BLE001 - 单组失败不阻断其它组
        msg = f"{type(exc).__name__}: {exc}"
        errors["A"] = msg
        rows.append({"kind": "group_error", "group": "A", "error": msg})

    # B / B2 / C：各自子进程，互不影响
    for group in groups[1:]:
        sub_rows = _run_sub_group(group, out_path, seed=seed, timeout=timeout)
        rows.extend(sub_rows)
        summary = _pick_summary(sub_rows)
        if summary:
            summaries[group] = summary
        for row in sub_rows:
            if row.get("kind") == "group_error":
                errors[group] = str(row.get("error") or "")

    elapsed_ms = int((time.time() - started) * 1000)

    def _num(group: str, *keys: str) -> Any:
        summary = summaries.get(group) or {}
        for key in keys:
            if summary.get(key) is not None:
                return summary.get(key)
        return None

    final = {
        "kind": "summary_all",
        "schema": "bench.all.v1",
        "seed": seed,
        "groups": groups,
        "errors": errors,
        "adopted": _num("A", "adopted"),
        "wired": _num("A", "wired"),
        "wired_rate": _num("A", "wired_rate"),
        "fitness_faithfulness": _num("A", "fitness_faithfulness"),
        "capability_gain": _num("B", "capability_gain"),
        "test_sensitivity": _num("C", "test_sensitivity"),
        "tokens": sum(int((summaries.get(g) or {}).get("tokens") or 0) for g in groups),
        "elapsed_ms": elapsed_ms,
        "verdict": "PASS" if not errors else "PARTIAL",
    }
    rows.append(final)
    write_jsonl(out_path, rows)
    return rows


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="benchmark：A 组 / 全部组")
    ap.add_argument("--group", default="a",
                    choices=["a", "all"], help="a=只跑 A 组；all=A+B+C（加 --with-b2 含 B2）")
    ap.add_argument("--with-b2", action="store_true", help="--group all 时额外跑 B2（需本地模型）")
    ap.add_argument("--tasks", default=str(DEFAULT_TASKS))
    ap.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--seed", type=int, default=20261225)
    ap.add_argument("--timeout", type=int, default=120)
    ap.add_argument("--skip-tests", action="store_true", help="只算 adopted/wired，不跑 pytest")
    ap.add_argument("--no-ledger-dynamic", action="store_true",
                    help="A 组改用固定任务集（默认按账本动态生成 adopted 集合）")
    args = ap.parse_args(argv)

    if args.group == "all":
        rows = run_group_all(
            Path(args.out), seed=args.seed, timeout=max(args.timeout, 300),
            include_b2=args.with_b2, skip_tests=args.skip_tests,
        )
        print(json.dumps(rows[0], ensure_ascii=False))
        print(json.dumps(rows[-1], ensure_ascii=False))
        print(f"wrote {len(rows)} rows -> {args.out}")
        return 0 if rows[-1].get("verdict") == "PASS" else 1

    if args.no_ledger_dynamic:
        tasks = load_tasks(Path(args.tasks))
    else:
        tasks = build_dynamic_tasks(read_ledger(Path(args.ledger)))
    if not tasks:
        print(f"no tasks in {args.tasks}", file=sys.stderr)
        return 2

    rows = run_group_a(
        tasks,
        ledger_path=Path(args.ledger),
        repo_root=REPO_ROOT,
        seed=args.seed,
        timeout=args.timeout,
        run_tests=not args.skip_tests,
    )
    out = write_jsonl(Path(args.out), rows)
    summary = rows[-1]
    print(json.dumps(summary, ensure_ascii=False))
    print(f"wrote {len(rows)} rows -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
