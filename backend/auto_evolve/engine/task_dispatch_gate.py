# -*- coding: utf-8 -*-
"""任务派单与验收门禁（从 AgenticCompany2 移植的最小治理层）。

AgenticCompany2 的 ``tasks/<slug>.json`` + ``scripts/task-runner.mjs`` 证明了：
「任务声明 → 派单门禁 → 验收范围校验」是并行施工防踩踏的最小充分单元。
本模块把其中 YANZHITI 尚缺的两道校验移植到既有 ``RealTaskQueue`` 上，
以被动判定形态供 daemon 派单链、人工派单、外部 worker 或未来并行执行器调用：

- ``check_overlaps``：检测多个活跃任务声明的源码目标是否重叠；
- ``check_scope``：检测工作区实际改动是否全部落在本任务允许范围内；
- ``changed_files_from_porcelain``：正确解析 ``git status --porcelain``，
  不 strip 首列（首列空格是状态位，strip 会把 ``" M x.py"`` 变成 ``"M x.py"``）；
- ``dispatch_gate`` / ``accept_gate``：组合入口，返回结构化判定，IO 异常按
  本仓约定 no_raise（记日志并返回 ok=False，不抛出打断调用方）。

双通道口径（2026-12-28 真实任务实测后补）：
- ``llm``：通用 LLM 改码执行器消费，目标必须过 ``RealTaskQueue.check_targets``
  白名单（与 ``_self_modifiable_files_for_prompt`` 同源）；
- ``external_wiring``：``kind=wiring`` / ``awaiting_external_executor`` 的接线任务，
  由外部 wiring_worker/人工消费。P3-F 契约刻意保留白名单外的真实目标
  （如 ``core/processor.py``），因此**不套通用 LLM 白名单**，只做同通道重叠与范围校验。

fallback 目标豁免：接线入队无法从 consumer_hint 解析出真实 ``.py`` 时会退化为
``auto_evolve/engine/feature_registry.py``；队列行由 ``feature_foundry`` 打上
``target_fallback=True``，门禁据此豁免其重叠判定，避免 24/24 的伪冲突。

基线范围校验：派单时工作区可能已存在他人/历史改动（脏工作树）。调用方可传入
派单瞬间的 ``baseline_files`` 快照，``check_scope`` 只检查基线之后的增量越界。

路径口径：队列 ``target_files`` 相对 ``backend/``（与 ``_self_modifiable_files_for_prompt``
一致），而 ``git status`` 路径相对仓库根（多一层 ``backend/``）；两种口径在
``_to_task_path`` 中统一归一化，避免范围校验全量误报。
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger("yzt.engine.task_dispatch_gate")

_ACTIVE_STATUS = frozenset(("pending", "in_progress"))
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_BACKEND_ROOT = Path(__file__).resolve().parents[2]  # .../backend
_REPO_ROOT = _BACKEND_ROOT.parent
FALLBACK_WIRING_TARGET = "auto_evolve/engine/feature_registry.py"


def normalize_path(path: Any) -> Optional[str]:
    """归一化相对路径；绝对路径或含 ``..`` 一律判非法（返回 None）。"""
    if not isinstance(path, str):
        return None
    rel = path.strip().replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return None
    return rel


def _to_task_path(path: Any) -> Optional[str]:
    """把 git 相对仓库根的路径与队列相对 backend/ 的路径统一为后者。"""
    rel = normalize_path(path)
    if rel is None:
        return None
    if rel.startswith("backend/"):
        rel = rel[len("backend/"):]
    return rel


def is_test_asset(path: str) -> bool:
    """与 ``RealTaskQueue.check_targets`` 同源口径：测试为只读验收资产。"""
    return path.startswith("tests/") or Path(path).name.startswith("test_")


def dispatch_channel(row: Any) -> str:
    """返回任务的执行通道：``external_wiring`` 或 ``llm``。

    与 ``RealTaskQueue.eligible_pending`` / ``_is_wiring_task`` 同源：
    wiring 任务永不进通用 LLM 执行器，故其白名单语义不同。
    """
    if not isinstance(row, dict):
        return "llm"
    if row.get("kind") == "wiring" or row.get("awaiting_external_executor") is True:
        return "external_wiring"
    if str(row.get("consumer") or "") == "wiring_worker":
        return "external_wiring"
    return "llm"


def source_targets(row: dict[str, Any]) -> list[str]:
    """取任务的非测试源码目标（去重、归一化）。"""
    raw = row.get("target_files") if isinstance(row, dict) else None
    out: list[str] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, (list, tuple)) else []:
        norm = _to_task_path(item)
        if norm and not is_test_asset(norm) and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def is_fallback_target(row: dict[str, Any], target: str) -> bool:
    """目标是否为接线入队的 fallback 占位（需队列行显式标记）。"""
    norm = _to_task_path(target)
    return (
        norm == FALLBACK_WIRING_TARGET
        and isinstance(row, dict)
        and row.get("target_fallback") is True
    )


def effective_targets(
    row: dict[str, Any], ignore_fallback: bool = True,
) -> list[str]:
    """参与重叠判定的有效目标（可按 fallback 标记豁免占位目标）。"""
    targets = source_targets(row)
    if not ignore_fallback:
        return targets
    return [t for t in targets if not is_fallback_target(row, t)]


def check_overlaps(
    rows: Iterable[dict[str, Any]], task_id: str, active_only: bool = True,
    ignore_fallback: bool = True, same_channel_only: bool = True,
) -> list[str]:
    """检测当前任务与其余任务的源码目标是否重叠。

    Args:
        rows: ``RealTaskQueue.load_all()`` 形态的队列行。
        task_id: 当前任务 id。
        active_only: True 只比 pending/in_progress（活跃任务防踩踏）；
            False 比全量声明（用于排查任务描述本身的文件冲突）。
        ignore_fallback: True 豁免标记了 ``target_fallback`` 的占位目标。
        same_channel_only: True 只比同执行通道的任务（LLM 与外部 wiring 不互相踩踏）。
    """
    items = [r for r in rows if isinstance(r, dict)]
    current = next((r for r in items if str(r.get("task_id")) == task_id), None)
    if current is None:
        return [f"找不到任务 {task_id}"]
    mine = set(effective_targets(current, ignore_fallback=ignore_fallback))
    channel = dispatch_channel(current)
    overlaps: list[str] = []
    for other in items:
        oid = str(other.get("task_id") or "")
        if not oid or oid == task_id:
            continue
        if active_only and str(other.get("status") or "") not in _ACTIVE_STATUS:
            continue
        if same_channel_only and dispatch_channel(other) != channel:
            continue
        for f in effective_targets(other, ignore_fallback=ignore_fallback):
            if f in mine:
                overlaps.append(f"{f}（与 {oid} 重叠）")
    return overlaps


def changed_files_from_porcelain(output: str, nul_separated: bool = False) -> list[str]:
    """解析 ``git status --porcelain`` 输出，保留重命名的新路径。

    不调用 ``strip()`` 处理整行：porcelain 前两字符为 XY 状态位，第三字符
    为空格，合法路径本身可能以空格开头；``strip()`` 会吞掉状态位与路径首空格。
    """
    raw_items = output.split("\0") if nul_separated else output.split("\n")
    files: list[str] = []
    seen: set[str] = set()
    skip_next = False
    for line in raw_items:
        if skip_next:
            skip_next = False
            continue
        if len(line) < 4:
            continue
        status, raw = line[:2], line[3:]
        if not nul_separated:
            raw = raw.strip()
        elif "R" in status or "C" in status:
            # -z 格式下重命名/复制是两条记录："XY NEW\0OLD\0"，第二条无状态位
            skip_next = True
        target = raw.split(" -> ")[-1] if " -> " in raw else raw
        if target.startswith('"') and target.endswith('"'):
            target = target[1:-1]
        norm = normalize_path(target)
        if norm and norm not in seen:
            seen.add(norm)
            files.append(norm)
    return files


def check_scope(
    changed_files: Iterable[str], allowed_files: Iterable[str],
    baseline_files: Optional[Iterable[str]] = None,
) -> list[str]:
    """返回超出允许范围的路径（统一为队列口径、测试资产不计入越界）。

    ``baseline_files`` 为派单瞬间的工作区改动快照：其中的路径视为任务前既存
    改动，不归责于本任务，避免全局脏工作树导致全量误报。
    """
    allowed = {
        norm for f in allowed_files
        if (norm := _to_task_path(f)) is not None
    }
    baseline = {
        norm for f in (baseline_files or [])
        if (norm := _to_task_path(f)) is not None
    }
    outside: list[str] = []
    seen: set[str] = set()
    for f in changed_files:
        norm = _to_task_path(f)
        if norm is None or is_test_asset(norm) or norm in baseline or norm in allowed or norm in seen:
            continue
        seen.add(norm)
        outside.append(norm)
    return outside


def load_rows(queue_path: Optional[Path] = None) -> list[dict[str, Any]]:
    """读取队列 JSONL；坏行跳过，读取失败返回空列表（no_raise）。"""
    from .real_task_queue import RealTaskQueue

    path = Path(queue_path) if queue_path is not None else RealTaskQueue.path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("[派单门禁] 队列读取失败 %s: %s", path, exc)
        return []
    rows = []
    for lineno, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("[派单门禁] 跳过坏行 %s:%d", path, lineno)
            continue
        if isinstance(obj, dict) and obj.get("task_id"):
            rows.append(obj)
    return rows


def _git_changed_files(root: Path) -> tuple[list[str], Optional[str]]:
    """在工作区执行 ``git status --porcelain -z``，返回 (文件列表, 错误)。"""
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain", "-z"],
            cwd=str(root), capture_output=True, check=False,
        )
    except OSError as exc:
        return [], f"git 执行失败: {exc}"
    if proc.returncode != 0:
        return [], f"git status 失败: {proc.stderr.decode('utf-8', 'replace').strip()[:200]}"
    return changed_files_from_porcelain(
        proc.stdout.decode("utf-8", "replace"), nul_separated=True,
    ), None


def _find_task(rows: list[dict[str, Any]], task_id: str) -> Optional[dict[str, Any]]:
    return next((r for r in rows if str(r.get("task_id")) == task_id), None)


def dispatch_gate(
    task_id: str,
    queue_path: Optional[Path] = None,
    root: Optional[Path] = None,
    check_worktree: bool = True,
    rows: Optional[list[dict[str, Any]]] = None,
    changed_files: Optional[list[str]] = None,
    baseline_files: Optional[list[str]] = None,
) -> dict[str, Any]:
    """派单门禁：白名单（仅 LLM 通道）+ 跨任务重叠 + 工作区范围合规。

    不修改队列或工作区，只输出判定；调用方据此决定是否放行。
    """
    result: dict[str, Any] = {
        "ok": False, "task_id": task_id, "dispatch_channel": "llm",
        "errors": [], "overlaps": [], "outside": [], "bad_targets": [],
        "whitelist_ok": False, "whitelist_deferred": False,
        "baseline_skipped": 0, "fallback_exempted": [],
    }
    if not _TASK_ID_RE.match(str(task_id)):
        result["errors"].append(f"非法任务 id: {task_id}")
        return result
    items = rows if rows is not None else load_rows(queue_path)
    row = _find_task(items, task_id)
    if row is None:
        result["errors"].append(f"找不到任务 {task_id}")
        return result
    channel = dispatch_channel(row)
    result["dispatch_channel"] = channel
    if str(row.get("status") or "") not in _ACTIVE_STATUS:
        result["errors"].append(f"任务状态不是 pending/in_progress: {row.get('status')}")
        return result

    targets = source_targets(row)
    result["fallback_exempted"] = [t for t in targets if is_fallback_target(row, t)]
    if channel == "external_wiring":
        # P3-F：外部 wiring worker 允许消费白名单外的真实目标（如 core/processor.py），
        # 不套通用 LLM 白名单；此时 whitelist_ok 置 None 表示「不适用」而非「通过」。
        result["whitelist_ok"] = None
        result["whitelist_deferred"] = True
    elif targets:
        from .real_task_queue import RealTaskQueue
        whitelist_ok, bad = RealTaskQueue.check_targets(targets)
        result["whitelist_ok"] = bool(whitelist_ok)
        result["bad_targets"] = bad
        if not whitelist_ok:
            result["errors"].append(f"目标文件未通过白名单: {', '.join(bad)}")

    overlaps = check_overlaps(items, task_id, active_only=True)
    result["overlaps"] = overlaps
    if overlaps:
        result["errors"].append(f"与其他活跃任务目标重叠: {'; '.join(overlaps)}")

    if check_worktree and targets:
        if changed_files is not None:
            files, git_err = list(changed_files), None
        else:
            files, git_err = _git_changed_files(Path(root) if root else _REPO_ROOT)
        if git_err:
            result["errors"].append(git_err)
        else:
            baseline = {
                norm for f in (baseline_files or [])
                if (norm := _to_task_path(f)) is not None
            }
            result["baseline_skipped"] = sum(
                1 for f in files
                if (norm := _to_task_path(f)) is not None and norm in baseline
            )
            outside = check_scope(files, targets, baseline_files=baseline_files)
            result["outside"] = outside
            if outside:
                result["errors"].append(f"工作区改动越界: {', '.join(outside)}")

    result["ok"] = not result["errors"]
    return result


def accept_gate(
    task_id: str,
    queue_path: Optional[Path] = None,
    root: Optional[Path] = None,
    rows: Optional[list[dict[str, Any]]] = None,
    changed_files: Optional[list[str]] = None,
    baseline_files: Optional[list[str]] = None,
) -> dict[str, Any]:
    """验收门禁：校验工作区改动全部落在本任务允许范围内。

    验收测试本身由调用方执行（本模块不跑 pytest，避免与现有验收链耦合）。
    """
    result: dict[str, Any] = {
        "ok": False, "task_id": task_id, "dispatch_channel": "llm",
        "errors": [], "outside": [], "changed": [], "baseline_skipped": 0,
    }
    items = rows if rows is not None else load_rows(queue_path)
    row = _find_task(items, task_id)
    if row is None:
        result["errors"].append(f"找不到任务 {task_id}")
        return result
    result["dispatch_channel"] = dispatch_channel(row)
    targets = source_targets(row)
    if changed_files is not None:
        files, git_err = list(changed_files), None
    else:
        files, git_err = _git_changed_files(Path(root) if root else _REPO_ROOT)
    if git_err:
        result["errors"].append(git_err)
        return result
    result["changed"] = files
    baseline = {
        norm for f in (baseline_files or [])
        if (norm := _to_task_path(f)) is not None
    }
    result["baseline_skipped"] = sum(
        1 for f in files
        if (norm := _to_task_path(f)) is not None and norm in baseline
    )
    outside = check_scope(files, targets, baseline_files=baseline_files)
    result["outside"] = outside
    if outside:
        result["errors"].append(f"超出任务允许的文件范围: {', '.join(outside)}")
    result["ok"] = not result["errors"]
    return result


def daemon_dispatch_check(
    task: dict[str, Any], mode: Optional[str] = None,
) -> dict[str, Any]:
    """供 daemon 派单前调用的薄封装（no_raise，不碰工作树）。

    ``YZT_DISPATCH_GATE_MODE`` / ``mode``：
    - ``advisory``（默认）：只记录判定，不阻断，零回归观察模式；
    - ``enforce``：门禁不通过时置 ``blocked=True``，由调用方跳过该任务；
    - ``off`` / 其它：不启用。

    不检查工作树（``check_worktree=False``）：daemon 启动时工作区可能带既有
    未提交改动，派单阶段只做「白名单 + 跨任务同通道重叠」判定，避免全局脏树误伤。
    """
    from .real_task_queue import RealTaskQueue

    active = (mode if mode is not None else os.environ.get(
        "YZT_DISPATCH_GATE_MODE", "advisory")).strip().lower()
    out: dict[str, Any] = {
        "enabled": active in ("advisory", "enforce"), "mode": active,
        "ok": True, "blocked": False, "overlaps": [], "outside": [], "errors": [],
    }
    if not out["enabled"]:
        return out
    try:
        gate = dispatch_gate(
            str(task.get("task_id") or ""),
            rows=RealTaskQueue.load_all(),
            check_worktree=False,
        )
        out.update({
            "ok": bool(gate["ok"]),
            "overlaps": list(gate["overlaps"]),
            "outside": list(gate["outside"]),
            "errors": list(gate["errors"]),
            "dispatch_channel": gate["dispatch_channel"],
            "fallback_exempted": list(gate["fallback_exempted"]),
        })
        out["blocked"] = active == "enforce" and not out["ok"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[派单门禁] 检查异常，按放行处理: %s", exc)
        out["errors"].append(f"门禁异常: {exc}")
    return out
