# -*- coding: utf-8 -*-
"""任务对账、预算预占与执行隔离治理层（学习 Paperclip + Orca + ACP 架构）。

从 Paperclip 公司层 / paperclip-orca-adapter / Orca 的组合中提炼四块 YANZHITI
尚缺的机制，按「纯新增、no_raise、可独立验证」原则落地：

1. **搁浅任务对账不变量**：已指派未关闭任务必须满足「活跃执行路径 / 持久等待理由 /
   明确终态」三者之一；超时租约与中断遗留可被识别并进入显式续接 wake + 有界重试。
2. **预算预占 + 费用与终态原子结账**：``BudgetLedger`` 在预占时拒超支，``settle``
   把费用与终态在同一落账流程中写入，避免「跑了没记账」。
3. **确定性 task→worktree 映射 + no-push 契约**：同 task 复用同一 ``pc-<id>``
   checkout；``assert_no_push`` 拒绝任何 git push，合入只能由人或审批面决定。
4. **stale-session 自愈 + 文件轮询取退出码**：CLI 会话 id 失效时清死 id 重开；
   进度写文件、退出码写 exit 文件，不抓 PTY 屏幕（保住精确 JSONL 与重启存活）。

所有路径口径与 ``task_dispatch_gate`` 一致（队列相对 backend/）；IO 异常按本仓
约定 no_raise，返回结构化判定，不打断调用方。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger("yzt.engine.task_reconciliation")

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_LEDGER = _BACKEND_ROOT / "auto_evolve" / "engine" / "data" / "task_budget_ledger.json"
_LEDGER_MAX_BYTES = 64 * 1024 * 1024  # 与 store.py 的 64MB 载入护栏同源
_TERMINAL_STATUS = frozenset(("resolved", "failed"))
_VALID_SETTLE_STATUS = frozenset(("resolved", "failed"))
_DEFAULT_LEASE_SECONDS = 3600.0
_DEFAULT_MAX_RETRY = 2
_DEFAULT_RETRY_BACKOFF_SEC = 30.0
_DEFAULT_BUDGET_TOKENS = 50000
_DEFAULT_BUDGET_COST_USD = 10.0
_STALE_SESSION_MARKERS = (
    "session not found", "no such session", "invalid session id",
    "unknown session", "stale session", "session has been closed",
)


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _atomic_write_json(path: Path, data: dict[str, Any]) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except OSError as exc:
        logger.warning("[对账] 原子写盘失败 %s: %s", path, exc)
        return False


def _safe_id(task_id: str) -> str:
    clean = "".join(ch for ch in str(task_id or "") if ch.isalnum() or ch in "_-")
    return clean[:24] or "task"


# ── 1. 搁浅任务对账不变量 ──────────────────────────────────────────────────

def _wait_reason(row: dict[str, Any]) -> str:
    if row.get("wake_token"):
        return str(row.get("wake_reason") or "wake_pending")
    if row.get("wait_reason"):
        return str(row["wait_reason"])
    if row.get("awaiting_external_executor") is True:
        return "awaiting_external_executor"
    return ""


def classify_task(
    row: dict[str, Any], now: Optional[float] = None,
    lease_seconds: float = _DEFAULT_LEASE_SECONDS,
) -> dict[str, str]:
    """按不变量分类单条任务：terminal / active / waiting / stranded。

    - terminal：``resolved`` / ``failed``，已关闭；
    - waiting：有持久等待理由（含 ``awaiting_external_executor``），合法暂停；
    - active：``pending`` 等待派单，或 ``in_progress`` 且租约未超；
    - stranded：``in_progress`` 租约超时，或 ``pending`` 带执行中断痕迹却无等待理由。
    """
    status = str(row.get("status") or "")
    if status in _TERMINAL_STATUS:
        return {"state": "terminal", "reason": "terminal"}
    reason = _wait_reason(row)
    if reason:
        return {"state": "waiting", "reason": reason}
    now = now if now is not None else time.time()
    raw_ts = row.get("started_ts")
    ts: Optional[float] = None
    if raw_ts is not None:
        try:
            ts = float(raw_ts)
        except (TypeError, ValueError):
            ts = None
    if status == "in_progress":
        if ts is None or (now - ts) > float(lease_seconds):
            return {"state": "stranded", "reason": "lease_expired"}
        return {"state": "active", "reason": "lease_valid"}
    if ts is not None:
        return {"state": "stranded", "reason": "interrupted_pending"}
    return {"state": "active", "reason": "awaiting_dispatch"}


def can_retry(
    row: dict[str, Any], now: Optional[float] = None,
    max_retry: int = _DEFAULT_MAX_RETRY,
    backoff_sec: float = _DEFAULT_RETRY_BACKOFF_SEC,
) -> tuple[bool, str]:
    """有界重试判据：返回 (allowed, reason)。

    ``backoff_sec`` 内的重试进入持久等待理由 ``retry_backoff``，不算违例；
    超过 ``max_retry`` 则置 ``retry_exhausted``，需要人工介入。
    """
    now = now if now is not None else time.time()
    count = int(row.get("retry_count") or 0)
    if count >= int(max_retry):
        return False, "retry_exhausted"
    raw = row.get("last_retry_ts")
    if raw is not None:
        try:
            if (now - float(raw)) < float(backoff_sec):
                return False, "retry_backoff"
        except (TypeError, ValueError):
            pass
    return True, "retry_allowed"


def request_wake(
    row: dict[str, Any], reason: str, now: Optional[float] = None,
) -> bool:
    """在队列行上物化幂等续接 wake；同 reason 已有未消费 wake 时不重复计数。"""
    if not isinstance(row, dict) or not row.get("task_id"):
        return False
    reason = str(reason or "reconcile_wake")[:160]
    now = now if now is not None else time.time()
    if row.get("wake_token") and row.get("wake_reason") == reason:
        return False
    row["wake_token"] = uuid.uuid4().hex
    row["wake_reason"] = reason
    row["wake_requested_at"] = _utc_now()
    row["wake_requested_ts"] = now
    row["wake_count"] = int(row.get("wake_count") or 0) + 1
    row.pop("wake_consumed_at", None)
    return True


def consume_wake(row: dict[str, Any]) -> bool:
    """消费 wake（由执行器接手时调用），清 token 并留审计时间。"""
    if not isinstance(row, dict) or not row.get("wake_token"):
        return False
    row.pop("wake_token", None)
    row.pop("wake_reason", None)
    row["wake_consumed_at"] = _utc_now()
    return True


def reconcile_assigned_tasks(
    rows: Optional[list[dict[str, Any]]] = None,
    queue_path: Optional[Path] = None,
    now: Optional[float] = None,
    lease_seconds: Optional[float] = None,
    max_retry: int = _DEFAULT_MAX_RETRY,
    backoff_sec: float = _DEFAULT_RETRY_BACKOFF_SEC,
    write_back: bool = True,
) -> dict[str, Any]:
    """对账全部已指派未关闭任务，返回结构化报告（no_raise）。

    不变量：每个 ``pending`` / ``in_progress`` 行必须落在 active / waiting /
    明确终态之一；stranded 行按有界重试转入显式 wake，超界记 violation。
    """
    from .real_task_queue import RealTaskQueue, _write_rows

    path = Path(queue_path) if queue_path is not None else RealTaskQueue.path()
    items = rows if rows is not None else RealTaskQueue.load_all()
    now = now if now is not None else time.time()
    if lease_seconds is None:
        raw = os.environ.get("YZT_REAL_TASK_LEASE_SECONDS", "").strip()
        try:
            lease_seconds = float(raw) if raw else _DEFAULT_LEASE_SECONDS
        except ValueError:
            lease_seconds = _DEFAULT_LEASE_SECONDS

    report: dict[str, Any] = {
        "ok": True, "states": {}, "stranded": [], "reclaimed": [],
        "wake_dispatched": [], "awaiting_wake": [], "violations": [],
        "auto_reclaimed": 0,
    }
    changed = False
    for row in items:
        if not isinstance(row, dict) or not row.get("task_id"):
            continue
        tid = str(row["task_id"])
        verdict = classify_task(row, now=now, lease_seconds=float(lease_seconds))
        state = verdict["state"]
        report["states"][state] = int(report["states"].get(state, 0)) + 1
        if state == "stranded":
            report["stranded"].append({"task_id": tid, "reason": verdict["reason"]})
            if verdict["reason"] == "lease_expired":
                row["status"] = "pending"
                row["reclaimed_at"] = _utc_now()
                row["reclaim_count"] = int(row.get("reclaim_count") or 0) + 1
                row.pop("started_at", None)
                row.pop("started_ts", None)
                changed = True
                report["reclaimed"].append(tid)
                report["auto_reclaimed"] += 1
            allowed, retry_reason = can_retry(
                row, now=now, max_retry=max_retry, backoff_sec=backoff_sec,
            )
            if not allowed:
                row["status"] = "pending"
                row["wait_reason"] = retry_reason
                row.pop("started_ts", None)
                changed = True
                report["awaiting_wake"].append({"task_id": tid, "reason": retry_reason})
                if retry_reason == "retry_exhausted":
                    report["violations"].append(
                        f"{tid}: 搁浅且重试已达上限({max_retry})，需人工介入"
                    )
            else:
                row["retry_count"] = int(row.get("retry_count") or 0) + 1
                row["last_retry_ts"] = now
                row["wait_reason"] = ""
                row["status"] = "pending"
                row.pop("started_ts", None)
                row.pop("started_at", None)
                if request_wake(row, f"reconcile:{verdict['reason']}", now=now):
                    changed = True
                    report["wake_dispatched"].append(tid)
        elif state == "waiting":
            if row.get("wake_token"):
                report["awaiting_wake"].append({
                    "task_id": tid, "reason": _wait_reason(row),
                })
        elif state == "active" and row.get("wake_token"):
            report["awaiting_wake"].append({
                "task_id": tid, "reason": str(row.get("wake_reason") or "wake"),
            })

    if write_back and changed and rows is None:
        if not _write_rows(path, items):
            report["errors"] = ["队列对账写盘失败"]
            report["ok"] = False
            return report
    report["ok"] = not report["violations"]
    return report


# ── 2. 预算预占 + 费用与终态原子结账 ────────────────────────────────────────

class BudgetLedger:
    """线程安全的预算预占与结账账本（原子写盘、64MB 护栏）。"""

    def __init__(
        self,
        path: Optional[Path] = None,
        token_limit: Optional[int] = None,
        cost_limit_usd: Optional[float] = None,
    ) -> None:
        self.path = Path(path or os.environ.get(
            "YZT_TASK_BUDGET_LEDGER", "") or _DEFAULT_LEDGER)
        self.token_limit = int(token_limit if token_limit is not None else os.environ.get(
            "YZT_TASK_BUDGET_TOKENS", _DEFAULT_BUDGET_TOKENS))
        self.cost_limit_usd = float(cost_limit_usd if cost_limit_usd is not None else os.environ.get(
            "YZT_TASK_BUDGET_COST_USD", _DEFAULT_BUDGET_COST_USD))
        self._lock = threading.RLock()
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        empty: dict[str, Any] = {
            "version": 1, "spent_tokens": 0, "spent_cost_usd": 0.0,
            "reservations": {}, "settled": {},
        }
        try:
            if not self.path.is_file() or self.path.stat().st_size > _LEDGER_MAX_BYTES:
                if self.path.is_file():
                    logger.warning("[预算] 账本超 64MB 护栏，拒绝载入: %s", self.path)
                return empty
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("version") == 1:
                raw.setdefault("reservations", {})
                raw.setdefault("settled", {})
                return raw
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("[预算] 账本读取失败，按空账本处理: %s", exc)
        return empty

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            res_tokens = sum(int(v.get("tokens") or 0)
                             for v in self._data["reservations"].values())
            res_cost = sum(float(v.get("cost_usd") or 0.0)
                           for v in self._data["reservations"].values())
            spent_tokens = int(self._data.get("spent_tokens") or 0)
            spent_cost = float(self._data.get("spent_cost_usd") or 0.0)
            return {
                "token_limit": self.token_limit,
                "cost_limit_usd": self.cost_limit_usd,
                "spent_tokens": spent_tokens,
                "spent_cost_usd": spent_cost,
                "reserved_tokens": res_tokens,
                "reserved_cost_usd": res_cost,
                "available_tokens": max(0, self.token_limit - spent_tokens - res_tokens),
                "available_cost_usd": max(0.0, self.cost_limit_usd - spent_cost - res_cost),
                "reservations": len(self._data["reservations"]),
            }

    def reserve(
        self, task_id: str, tokens: int, cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        """预占预算；同 task 幂等，超上限拒绝且不落账。"""
        tid = str(task_id or "").strip()
        amt = max(0, int(tokens))
        cost = max(0.0, float(cost_usd))
        if not tid:
            return {"ok": False, "reason": "empty_task_id"}
        with self._lock:
            existing = self._data["reservations"].get(tid)
            if existing is not None:
                return {"ok": True, "reason": "already_reserved",
                        "reservation_id": existing.get("id")}
            snap = self.snapshot()
            if snap["available_tokens"] < amt or snap["available_cost_usd"] < cost:
                return {"ok": False, "reason": "budget_exceeded", "snapshot": snap}
            rid = uuid.uuid4().hex
            self._data["reservations"][tid] = {
                "id": rid, "tokens": amt, "cost_usd": cost, "reserved_at": _utc_now(),
            }
            if not _atomic_write_json(self.path, self._data):
                del self._data["reservations"][tid]
                return {"ok": False, "reason": "write_failed"}
            return {"ok": True, "reason": "reserved", "reservation_id": rid}

    def release(self, task_id: str) -> bool:
        """释放预占（任务降级/异常时），不记入 spent。"""
        tid = str(task_id or "")
        with self._lock:
            if tid not in self._data["reservations"]:
                return False
            del self._data["reservations"][tid]
            return _atomic_write_json(self.path, self._data)

    def settle(
        self,
        task_id: str,
        final_status: str,
        actual_tokens: int = 0,
        actual_cost_usd: float = 0.0,
        queue_path: Optional[Path] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """把费用与终态在同一落账流程中提交，避免「跑了没记账」。

        ``queue_path`` 非空时同时原子更新队列行的 ``status`` 与费用字段；
        任一步失败会回滚已写内容，保证账本与队列一致。
        """
        tid = str(task_id or "").strip()
        status = str(final_status or "").strip()
        if not tid or status not in _VALID_SETTLE_STATUS:
            return {"ok": False, "reason": "invalid_settle_args"}
        from .real_task_queue import _read_rows, _write_rows

        qpath = Path(queue_path) if queue_path is not None else None
        with self._lock:
            before = json.dumps(self._data, ensure_ascii=False)
            qrows = _read_rows(qpath) if qpath is not None else None
            q_before = json.dumps(qrows, ensure_ascii=False) if qrows is not None else None
            try:
                self._data["reservations"].pop(tid, None)
                self._data.setdefault("spent_tokens", 0)
                self._data.setdefault("spent_cost_usd", 0.0)
                self._data["spent_tokens"] += max(0, int(actual_tokens))
                self._data["spent_cost_usd"] += max(0.0, float(actual_cost_usd))
                self._data["settled"][tid] = {
                    "status": status, "tokens": max(0, int(actual_tokens)),
                    "cost_usd": max(0.0, float(actual_cost_usd)),
                    "settled_at": _utc_now(),
                }
                if not _atomic_write_json(self.path, self._data):
                    raise RuntimeError("ledger_write_failed")
                if qrows is not None:
                    hit = False
                    for row in qrows:
                        if str(row.get("task_id") or "") == tid:
                            row["status"] = status
                            row["tokens_used"] = max(0, int(actual_tokens))
                            row["cost_usd"] = max(0.0, float(actual_cost_usd))
                            row["budget_settled_at"] = _utc_now()
                            row.pop("started_ts", None)
                            if status == "resolved":
                                row["resolved_at"] = _utc_now()
                            else:
                                row["failure_reason"] = "budget_settled_failed"
                            if extra:
                                row.update(extra)
                            hit = True
                            break
                    if not hit or not _write_rows(qpath, qrows):
                        raise RuntimeError("queue_write_failed")
            except Exception as exc:  # noqa: BLE001
                self._data = json.loads(before)
                _atomic_write_json(self.path, self._data)
                if qrows is not None and q_before is not None:
                    _write_rows(qpath, json.loads(q_before))
                logger.warning("[预算] 结账回滚 %s: %s", tid, exc)
                return {"ok": False, "reason": str(exc)[:160]}
            return {"ok": True, "reason": "settled", "status": status}


# ── 3. 确定性 task→worktree 映射 + no-push 契约 ────────────────────────────

def task_worktree_name(task_id: str) -> str:
    """确定性 worktree 名 ``pc-<id>-<sha1[:8]>``，同 task 永远映射同一目录。"""
    tid = str(task_id or "").strip()
    digest = hashlib.sha1(tid.encode("utf-8")).hexdigest()[:8]
    return f"pc-{_safe_id(tid)}-{digest}"


def assert_no_push(argv: Iterable[str]) -> bool:
    """no-push 契约：拒绝任何 git push（含 ``-C`` / ``-c`` / ``--git-dir`` 形式）。"""
    args = [str(a) for a in (argv or [])]
    if not args or os.path.basename(args[0]).lower() != "git":
        return True  # 非 git 命令不在本契约管辖范围
    i = 1
    while i < len(args):
        arg = args[i]
        if arg in ("-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"):
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        return arg != "push"
    return True


def ensure_task_worktree(
    repo_root: str,
    task_id: str,
    base_commit: Optional[str] = None,
    timeout: int = 180,
) -> Optional[Path]:
    """确定性创建/复用任务 worktree；失败返回 None（回退 live，不抛）。"""
    from . import lineage_worktree as lw

    root = os.path.abspath(str(repo_root or "") or ".")
    name = task_worktree_name(task_id)
    if not name.startswith("pc-"):
        return None
    dst = Path(lw._worktree_base(root)) / name
    if dst.is_dir() and ((dst / ".git").exists() or (dst / ".git").is_file()):
        return dst
    if dst.exists():
        logger.warning("[任务 worktree] 落点被非 worktree 占用: %s", dst)
        return None
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("[任务 worktree] 无法创建根目录: %s", exc)
        return None
    ref = str(base_commit or "HEAD")
    rc, _out, err = lw._git_run(
        root, ["worktree", "add", "--detach", str(dst), ref], timeout=timeout,
    )
    if rc != 0:
        logger.warning("[任务 worktree] add 失败(rc=%s): %s", rc, (err or "")[:200])
        lw.remove_worktree(root, str(dst))
        return None
    if not lw._seed_eval_data(root, dst):
        lw.remove_worktree(root, str(dst))
        return None
    logger.info("[任务 worktree] %s → %s", task_id, dst)
    return dst


def remove_task_worktree(repo_root: str, task_id: str) -> bool:
    """按确定性映射清理任务 worktree。"""
    from . import lineage_worktree as lw

    root = os.path.abspath(str(repo_root or "") or ".")
    dst = Path(lw._worktree_base(root)) / task_worktree_name(task_id)
    return lw.remove_worktree(root, str(dst))


# ── 4. stale-session 自愈 + 文件轮询取退出码 ────────────────────────────────

class SessionFileStore:
    """以 worktree 下的 JSON 文件保存 CLI session id（可供清除自愈）。"""

    def __init__(self, worktree_root: str, task_id: str) -> None:
        self.path = (
            Path(worktree_root) / ".yanzhiti-data" / "sessions"
            / f"{_safe_id(task_id)}.json"
        )

    def get(self) -> Optional[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            sid = str(data.get("session_id") or "").strip()
            return sid or None
        except (OSError, json.JSONDecodeError, AttributeError):
            return None

    def set(self, session_id: str) -> bool:
        return _atomic_write_json(
            self.path, {"session_id": str(session_id or ""), "updated_at": _utc_now()},
        )

    def clear(self) -> bool:
        """清除失效 session id；下次同 worktree 运行自动开新会话。"""
        try:
            if self.path.is_file():
                self.path.unlink()
            return True
        except OSError as exc:
            logger.warning("[stale-session] 清除失败 %s: %s", self.path, exc)
            return False


def run_with_file_polling(
    cmd: list[str],
    *,
    worktree_root: str,
    task_id: str,
    stdout_file: Optional[Path] = None,
    exit_file: Optional[Path] = None,
    poll_interval: float = 0.5,
    timeout: Optional[float] = None,
) -> dict[str, Any]:
    """文件轮询执行 CLI：进度落文件、退出码落 exit 文件，不抓 PTY 屏幕。

    ``exit_file`` 由被调脚本写入；若进程结束而未写，则用 ``proc.returncode``
    补写，保证下游轮询总能拿到退出码。检测到 stale-session 特征时自动清除
    存储中的旧 session id，返回 ``stale_session=True`` 供调用方重开会话。
    """
    root = Path(worktree_root)
    data_dir = root / ".yanzhiti-data" / "runs"
    data_dir.mkdir(parents=True, exist_ok=True)
    tag = _safe_id(task_id)
    out_path = Path(stdout_file) if stdout_file else data_dir / f"{tag}.stdout.log"
    exit_path = Path(exit_file) if exit_file else data_dir / f"{tag}.exit"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    exit_path.parent.mkdir(parents=True, exist_ok=True)
    for p in (out_path, exit_path):
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass

    t0 = time.monotonic()
    timed_out = False
    try:
        with out_path.open("ab") as out:
            proc = subprocess.Popen(
                [str(a) for a in cmd], cwd=str(root),
                stdout=out, stderr=subprocess.STDOUT, shell=False,
            )
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if exit_path.is_file():
                    rc = proc.poll()
                    if rc is not None:
                        break
                if timeout is not None and (time.monotonic() - t0) > float(timeout):
                    timed_out = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    rc = proc.returncode
                    break
                time.sleep(max(0.05, float(poll_interval)))
    except OSError as exc:
        return {"ok": False, "exit_code": -1, "timed_out": False,
                "stale_session": False, "error": f"spawn_failed: {exc}",
                "stdout_file": str(out_path), "exit_file": str(exit_path)}

    if not exit_path.is_file():
        try:
            exit_path.write_text(str(rc if rc is not None else -1), encoding="utf-8")
        except OSError:
            pass

    tail = ""
    try:
        with out_path.open("rb") as fh:
            fh.seek(max(0, fh.seek(0, os.SEEK_END) - 8192))
            tail = fh.read().decode("utf-8", "replace").lower()
    except OSError:
        pass
    stale = any(marker in tail for marker in _STALE_SESSION_MARKERS)
    cleared = SessionFileStore(root, task_id).clear() if stale else False
    return {
        "ok": rc == 0 and not timed_out,
        "exit_code": rc,
        "timed_out": timed_out,
        "stale_session": stale and cleared,
        "stdout_file": str(out_path),
        "exit_file": str(exit_path),
        "elapsed_sec": round(time.monotonic() - t0, 3),
    }
