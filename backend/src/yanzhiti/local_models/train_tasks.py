# -*- coding: utf-8 -*-
"""训练任务管理（DiffSynth-WebUI 任务化训练范式移植）。

把"建任务 → 跑训练 → 看 Loss 曲线 → 取产物"变成可查询的任务对象：

- 任务落盘 ``~/.yanzhiti/train_tasks/``：``tasks.jsonl`` 状态账本 +
  每任务独立日志 ``<task_id>.log``；
- 执行体默认是 ``agents/skills/llm-scratch-zh/scripts/train_cli.py``
  （pretrain/sft/lora 三模式），子进程运行、日志实时解析出 Loss 曲线
  （``loss_curve.json``），进程退出后自动结算状态；
- 量化等前向参数通过 ``extra_args`` 原样透传（NF4 等
  bitsandbytes 能力在底层 trainer 就绪后即可启用，无需改本层）。

纯标准库，无 torch 依赖；训练依赖缺失时任务进入 failed 并保留日志。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

TRAIN_CLI = (
    Path(__file__).resolve().parent.parent
    / "agents" / "skills" / "llm-scratch-zh" / "scripts" / "train_cli.py"
)

MODES = {"pretrain", "sft", "lora"}
_LOSS_RE = re.compile(r"loss[=:\s]+([0-9]+\.[0-9]+)", re.IGNORECASE)
_POLL_SECONDS = 2.0


def get_tasks_dir() -> Path:
    raw = os.environ.get("YANZHITI_DATA_ROOT")
    root = Path(raw).expanduser() if raw else Path.home() / ".yanzhiti"
    d = root / "train_tasks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ledger_path() -> Path:
    return get_tasks_dir() / "tasks.jsonl"


class TrainTaskError(Exception):
    pass


# ---------------------------------------------------------------------------
# ledger helpers (jsonl: append-only records; last record per id wins)
# ---------------------------------------------------------------------------
def _load_records() -> list[dict]:
    path = _ledger_path()
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def _append(record: dict) -> None:
    with _ledger_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _latest_by_id() -> dict[str, dict]:
    """按 task_id 顺序合并全部记录（后写覆盖同名字段，保留 log 等基础信息）。"""
    latest: dict[str, dict] = {}
    for rec in _load_records():
        tid = rec.get("task_id")
        if tid:
            merged = latest.get(tid, {})
            merged.update(rec)
            latest[tid] = merged
    return latest


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------
def create_task(
    mode: str,
    corpus: str | Path,
    out: str | Path,
    epochs: int = 1,
    lr: float = 5e-4,
    batch_size: int = 8,
    device: str = "cpu",
    lora_rank: int = 8,
    extra_args: Optional[list[str]] = None,
) -> dict[str, Any]:
    """创建并立即启动一个训练任务，返回任务快照。"""
    if mode not in MODES:
        raise TrainTaskError(f"mode must be one of {sorted(MODES)}")
    corpus_path = Path(corpus).expanduser()
    if not corpus_path.is_file():
        raise TrainTaskError(f"corpus not found: {corpus_path}")
    if not TRAIN_CLI.is_file():
        raise TrainTaskError(
            f"train CLI missing: {TRAIN_CLI}",
        )

    task_id = f"train-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    tasks_dir = get_tasks_dir()
    log_path = tasks_dir / f"{task_id}.log"
    out_path = Path(out).expanduser()

    cmd = [
        sys.executable,
        str(TRAIN_CLI),
        "--mode", mode,
        "--corpus", str(corpus_path),
        "--out", str(out_path),
        "--epochs", str(int(epochs)),
        "--lr", str(float(lr)),
        "--batch-size", str(int(batch_size)),
        "--device", device,
        "--lora-rank", str(int(lora_rank)),
    ]
    cmd += [str(a) for a in (extra_args or [])]

    record = {
        "task_id": task_id,
        "status": "running",
        "mode": mode,
        "corpus": str(corpus_path),
        "out": str(out_path),
        "cmd": cmd,
        "log": str(log_path),
        "pid": None,
        "loss_points": 0,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "ended_at": None,
        "returncode": None,
        "error": None,
    }
    log_path.write_text("", encoding="utf-8")
    try:
        proc = subprocess.Popen(  # noqa: S603
            cmd,
            stdout=open(log_path, "ab"),
            stderr=subprocess.STDOUT,
            cwd=str(tasks_dir),
        )
    except OSError as exc:
        record["status"] = "failed"
        record["error"] = f"spawn failed: {exc}"
        record["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _append(record)
        return record

    record["pid"] = proc.pid
    _append(record)

    thread = threading.Thread(
        target=_monitor,
        args=(task_id, proc, log_path),
        daemon=True,
        name=f"yanzhiti-train-{task_id}",
    )
    thread.start()
    return record


def _monitor(task_id: str, proc: subprocess.Popen, log_path: Path) -> None:
    """轮询子进程：增量解析 Loss → 更新曲线 → 结算最终状态。"""
    offset = 0
    loss_count = 0
    while proc.poll() is None:
        offset, loss_count = _consume_log(log_path, offset, loss_count)
        time.sleep(_POLL_SECONDS)
    offset, loss_count = _consume_log(log_path, offset, loss_count)
    code = proc.returncode
    final = {
        "task_id": task_id,
        "status": "done" if code == 0 else "failed",
        "returncode": code,
        "loss_points": loss_count,
        "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "error": None if code == 0 else f"exit code {code}（详见日志）",
    }
    _append(final)


def _consume_log(log_path: Path, offset: int, loss_count: int) -> tuple[int, int]:
    try:
        size = log_path.stat().st_size
    except OSError:
        return offset, loss_count
    if size <= offset:
        return offset, loss_count
    curve_updates: list[float] = []
    with log_path.open("rb") as fh:
        fh.seek(offset)
        chunk = fh.read(size - offset).decode("utf-8", errors="replace")
    offset = size
    for match in _LOSS_RE.finditer(chunk):
        curve_updates.append(float(match.group(1)))
    if curve_updates:
        loss_count += len(curve_updates)
        _append_curve_batch(loss_count, curve_updates)
    return offset, loss_count


_curve_lock = threading.Lock()


def _append_curve_batch(total: int, points: list[float]) -> None:
    with _curve_lock:
        path = get_tasks_dir() / "loss_curves.jsonl"
        payload = {
            "points_total": total,
            "values": points,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def get_task(task_id: str) -> dict[str, Any]:
    task = _latest_by_id().get(task_id)
    if task is None:
        raise TrainTaskError(f"task not found: {task_id}")
    task = dict(task)
    task["loss_curve"] = read_loss_curve(task_id)
    return task


def list_tasks() -> list[dict[str, Any]]:
    return sorted(
        _latest_by_id().values(),
        key=lambda r: r.get("created_at", ""),
        reverse=True,
    )


def read_loss_curve(task_id: str) -> list[float]:
    """按时间顺序聚合某任务的全部 Loss 点（近似曲线）。"""
    path = get_tasks_dir() / "loss_curves.jsonl"
    if not path.exists():
        return []
    values: list[float] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        vals = rec.get("values") or []
        values.extend(float(v) for v in vals)
    return values


def cancel_task(task_id: str) -> dict[str, Any]:
    task = _latest_by_id().get(task_id)
    if task is None:
        raise TrainTaskError(f"task not found: {task_id}")
    pid = task.get("pid")
    cancelled: dict[str, Any] = {
        "task_id": task_id,
        "status": "cancelled",
        "ended_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if pid and task.get("status") == "running":
        try:
            if os.name == "nt":
                subprocess.run(  # noqa: S603,S607
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    check=False,
                    capture_output=True,
                )
            else:
                import signal

                os.kill(pid, signal.SIGTERM)
        except OSError as exc:
            cancelled["error"] = f"kill failed: {exc}"
    _append(cancelled)
    return cancelled
