# -*- coding: utf-8 -*-
"""真实工程债任务队列（最小真实闭环阶段 1）。

设计原则：
- 队列是**人工确认过**的真实任务源，不接合成遥测（parse_json / send_email 等）。
- 目标文件必须落在 ``llm_rsi._self_modifiable_files_for_prompt()`` 白名单内，
  否则 daemon 的执行期硬门必然拒绝，任务结构性不可达（假绿）。
- 只追加 / 原地改 status，不删除历史行；写入走临时文件 + os.replace 原子替换。
- 默认路径可被 ``YZT_REAL_TASK_QUEUE`` 覆盖：验证脚本用临时队列，
  避免干扰正在运行的常驻 daemon。

字段（每行一条 JSON）：
    task_id, title, target_files, acceptance_test, status, priority,
    evidence, created_at, resolved_at, whitelist_ok
    status: pending | in_progress | resolved | failed
    in_progress 额外带 started_at(ISO) + started_ts(epoch) 作为租赁时间戳；
    超时的 in_progress 由 reclaim_stale_in_progress() 回收为 pending。
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.real_task_queue")

_DEFAULT_PATH = Path(__file__).resolve().parent / "data" / "real_task_queue.jsonl"
_VALID_STATUS = ("pending", "in_progress", "resolved", "failed")

# in_progress 租赁时长：超过这个墙钟秒数仍卡在 in_progress 视为僵尸任务，
# 由 daemon 每轮开始前回收为 pending。默认 3600s（1 小时）远大于实测单轮
# 最长耗时（纯 reasoning 模型 10+ 分钟），不会误伤正在执行的任务。
_LEASE_ENV = "YZT_REAL_TASK_LEASE_SECONDS"
_DEFAULT_LEASE_SECONDS = 3600.0


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _queue_path() -> Path:
    override = os.environ.get("YZT_REAL_TASK_QUEUE", "").strip()
    return Path(override) if override else _DEFAULT_PATH


def _read_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("[真实任务] 跳过坏行 %s:%d", path, lineno)
                    continue
                if isinstance(obj, dict) and obj.get("task_id"):
                    rows.append(obj)
    except OSError as exc:
        logger.warning("[真实任务] 读取队列失败: %s", exc)
    return rows


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        os.replace(tmp, path)
        return True
    except OSError as exc:
        logger.error("[真实任务] 写队列失败: %s", exc)
        return False


class RealTaskQueue:
    """真实任务队列的极简存取层（无第三方依赖）。"""

    @classmethod
    def path(cls) -> Path:
        return _queue_path()

    @classmethod
    def load_all(cls) -> list[dict[str, Any]]:
        return _read_rows(cls.path())

    @classmethod
    def eligible_pending(cls) -> list[dict[str, Any]]:
        """返回可由通用 real-task LLM 执行器消费的 pending 任务。

        P3-F：wiring 任务与通用 LLM 改码执行器解耦（consumer=wiring_worker），
        即使 whitelist_ok=True 也绝不进入通用执行器；交给外部 wiring worker/人工。
        """
        return [r for r in cls.load_all()
                if r.get("status") == "pending"
                and r.get("whitelist_ok") is True
                and not cls._is_wiring_task(r)
                and str(r.get("consumer") or "") != "wiring_worker"]

    @classmethod
    def pending_wiring_tasks(cls) -> list[dict[str, Any]]:
        """返回待外部 wiring worker/人工处理的 pending wiring 任务（可检出）。"""
        return [dict(r) for r in cls.load_all()
                if r.get("status") == "pending" and cls._is_wiring_task(r)]

    @classmethod
    def next_pending(cls) -> Optional[dict[str, Any]]:
        """取优先级最高（数字最小）的一条可执行 pending 且白名单已确认的任务。"""
        rows = cls.eligible_pending()
        if not rows:
            return None
        rows.sort(key=lambda r: (int(r.get("priority", 99) or 99),
                                 str(r.get("created_at", ""))))
        return dict(rows[0])

    @classmethod
    def is_configured_and_drained(cls) -> bool:
        """队列文件存在且没有可执行任务 → True（守护应停在此处，不回落合成遥测）。

        判断依据：
        - 队列文件不存在 = 未启用真实任务模式 → False，保留原合成回退；
        - 文件存在但 pending/in_progress 均为 0（或仅剩白名单未确认的死任务）
          → True，避免 daemon 空转进 self_heal 循环烧限流额度并触发 safe-delete。
        读取失败时返回 False，宁可继续原路径也不误停车。
        """
        try:
            if not cls.path().exists():
                return False
            return not cls.eligible_pending()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[真实任务] 队列排空检查失败: %s", exc)
            return False

    @classmethod
    def _transition(cls, task_id: str, status: str,
                    extra: Optional[dict[str, Any]] = None) -> bool:
        if status not in _VALID_STATUS:
            raise ValueError(f"非法任务状态: {status}")
        rows = cls.load_all()
        hit = False
        for row in rows:
            if row.get("task_id") == task_id:
                row["status"] = status
                if status == "resolved":
                    row["resolved_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                if extra:
                    row.update(extra)
                hit = True
        if not hit:
            logger.warning("[真实任务] 未找到 task_id=%s，无法改为 %s", task_id, status)
            return False
        return _write_rows(cls.path(), rows)

    @classmethod
    def mark_in_progress(cls, task_id: str) -> bool:
        # 打租赁时间戳：没有它，超时的 in_progress 无法与「刚被取走」区分，
        # 停车闸会把僵尸任务误判为「队列已排空」而永久挂起（2026-12-19 缺口）。
        return cls._transition(task_id, "in_progress", {
            "started_at": _utc_now(),
            "started_ts": time.time(),
        })

    @classmethod
    def _is_wiring_task(cls, row: dict[str, Any]) -> bool:
        """接线任务标记（P1-A2/P3-F）：不得被通用执行器当作普通验收用例消费或判 resolved。"""
        return (str(row.get("kind") or "") == "wiring"
                or str(row.get("consumer") or "") == "wiring_worker"
                or str(row.get("task_id") or "").startswith("wiring_"))

    @classmethod
    def mark_resolved(cls, task_id: str, extra: Optional[dict[str, Any]] = None) -> bool:
        # P1-A2：wiring 任务必须真复检（grep 生产引用），禁止 resolved_without_change。
        rows = cls.load_all()
        row = next((r for r in rows if str(r.get("task_id")) == str(task_id)), None)
        if row is not None and cls._is_wiring_task(row):
            try:
                from .feature_foundry import recheck_wiring_task

                info = recheck_wiring_task(row)
            except Exception as exc:  # noqa: BLE001
                info = {"outcome": "pending", "wired": False,
                        "wiring_last_error": f"recheck_exception: {str(exc)[:200]}"}
            row.update({k: v for k, v in info.items() if k != "outcome"})
            row.pop("resolved_without_change", None)
            if info.get("outcome") == "wired":
                row["status"] = "resolved"
                row["resolution"] = "wiring_verified: feature_registry 生产引用命中"
                row["resolved_at"] = _utc_now()
            elif info.get("outcome") == "unwired_expired":
                # 复检达上限：置终态（failed），与既有队列状态机兼容，停止反复重检。
                row["status"] = "failed"
                row["resolution"] = "unwired_expired: 复检达上限仍未接线（终态）"
                row["failure_reason"] = "unwired_expired: 复检达上限仍未接线"
                row.pop("resolved_at", None)
                row.pop("started_at", None)
                row.pop("started_ts", None)
            else:
                row["status"] = "pending"
                row.pop("resolved_at", None)
                row.pop("started_at", None)
                row.pop("started_ts", None)
                row["resolution"] = "wiring_pending: 未接线，保留待办等待复检"
            try:
                return _write_rows(cls.path(), rows)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[真实任务] wiring 状态回写失败: %s", exc)
                return False
        return cls._transition(task_id, "resolved", extra)

    @classmethod
    def mark_failed(cls, task_id: str, reason: str = "") -> bool:
        return cls._transition(task_id, "failed", {"failure_reason": reason[:300]})

    @classmethod
    def requeue_degraded(cls, task_id: str, reason: str = "") -> bool:
        """裁判进程失效时把任务退回 pending（不烧队列）。

        与 mark_failed 的区别：失败原因是**裁判本身坏了**（acceptance
        pytest 秒退 rc=5、subprocess 全线失效），不是任务不可解。标 failed
        会让 22 条真实任务在 daemon 劣化期被一次性烧光（2026-12-21 事故）。
        退回 pending 让 watchdog 重启 daemon 后能重新评测这些任务。
        记 degraded_count 供诊断「同一任务被劣化打断几次」，超过阈值时
        由调用方决定是否降级处理，避免无限重试。
        """
        rows = cls.load_all()
        hit = False
        for row in rows:
            if str(row.get("task_id", "")) != str(task_id):
                continue
            row["status"] = "pending"
            row["degraded_count"] = int(row.get("degraded_count") or 0) + 1
            row["last_degraded_reason"] = reason[:300]
            row.pop("started_at", None)
            row.pop("started_ts", None)
            hit = True
            break
        if not hit:
            logger.warning("[真实任务] requeue_degraded 未找到 task_id=%s", task_id)
            return False
        return _write_rows(cls.path(), rows)

    @classmethod
    def reclaim_stale_in_progress(
        cls, lease_seconds: Optional[float] = None,
    ) -> list[str]:
        """把超时的 in_progress 任务重置为 pending，返回被回收的 task_id 列表。

        背景：daemon 在任务执行中被强杀（watchdog 超时、系统休眠、手动 kill）
        时，队列会永久留下 in_progress。停车闸只认 eligible_pending，于是
        daemon 会以为「队列已排空」而挂起，用户新加的任务也永远等不到执行。

        判据是**墙钟**而非轮数：轮时长会随模型/限流漂移（实测 38s~10min），
        轮数窗口在不同负载下含义完全不同（同 RSI 引擎僵尸循环修复的教训）。

        无 started_ts 的历史 in_progress 行一律视为僵尸：新代码取任务必打
        时间戳，没打只可能是旧版本崩溃遗留，否则它永远无法被回收。

        写盘失败时不报告回收成功（避免调用方误以为任务已复活）。
        """
        if lease_seconds is None:
            raw = os.environ.get(_LEASE_ENV, "").strip()
            try:
                lease_seconds = float(raw) if raw else _DEFAULT_LEASE_SECONDS
            except ValueError:
                logger.warning("[真实任务] %s 非法值 %r，使用默认 %.0fs",
                               _LEASE_ENV, raw, _DEFAULT_LEASE_SECONDS)
                lease_seconds = _DEFAULT_LEASE_SECONDS
        timeout = float(lease_seconds)
        now = time.time()
        rows = cls.load_all()
        reclaimed: list[str] = []
        stamp = _utc_now()
        for row in rows:
            if row.get("status") != "in_progress":
                continue
            raw_ts = row.get("started_ts")
            stale = True  # 老行无时间戳 = 旧版崩溃遗留，直接回收
            if raw_ts is not None:
                try:
                    stale = (now - float(raw_ts)) > timeout
                except (TypeError, ValueError):
                    stale = True
            if not stale:
                continue
            row["status"] = "pending"
            row["reclaimed_at"] = stamp
            row["reclaim_count"] = int(row.get("reclaim_count") or 0) + 1
            reclaimed.append(str(row.get("task_id", "")))
        if reclaimed and not _write_rows(cls.path(), rows):
            logger.error("[真实任务] 回收 %d 条僵尸任务但写盘失败", len(reclaimed))
            return []
        if reclaimed:
            logger.warning("[真实任务] 超时 in_progress 已回收为 pending: %s",
                           ", ".join(reclaimed))
        return reclaimed

    @classmethod
    def check_targets(cls, target_files: list[str]) -> tuple[bool, list[str]]:
        """入队前预检：非测试目标文件是否落在可修改白名单内。

        2026-12-23 P0-2：tests/ 与 test_*.py 一律为只读验收资产，不算写目标；
        若 ``target_files`` 同时列了源码与测试（如 llama.cpp 任务），只要求
        源码部分在白名单内，执行端只会去改非测试源码文件。
        """
        try:
            from .llm_rsi import _self_modifiable_files_for_prompt
            allowed = set(_self_modifiable_files_for_prompt())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[真实任务] 白名单读取失败: %s", exc)
            return False, []
        non_test = [
            f for f in (target_files or [])
            if not os.path.basename(str(f)).startswith("test_")
            and not str(f).replace("\\", "/").startswith("tests/")
        ]
        bad = [f for f in non_test if f not in allowed]
        return (not bad and bool(non_test)), bad
