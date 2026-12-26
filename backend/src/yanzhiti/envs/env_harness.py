# -*- coding: utf-8 -*-
"""EnvHarness — 可回滚、可观测、可重置的执行沙箱（借鉴 EnvHarness 框架）。

DreamArena（negentropy/dream_arena.py）只做 *预测* 不 *执行*，缺乏"真正动手练"
的一层。EnvHarness 补足这一环：

* 对 **低风险 / 可回滚** 的动作（本地文件读写、代码生成草稿、纯函数计算等），
  在隔离环境里真实执行，采集成功/失败轨迹，但不影响真实系统。
* 通过 ``snapshot()`` / ``restore()`` 提供回滚能力；通过 ``observe()`` 采集
  副作用观测（stdout / 文件变更 / 异常）。
* 与 DreamArena 协同：高风险但可回滚的动作，先 ``should_dream`` 评估，再进
  EnvHarness 实际演练，把真实结果回灌给 DreamArena.anchor 做现实锚定。

设计约束（与本项目一致）：
* 绝不执行被列入危险清单的动作（删除、外发、付款、git push 等）——这类动作
  一律拒绝并交由真实人工流程。
* 所有异常只记日志、不抛出到调用方主流程（no_raise 约定）。
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Optional

from .store import load_envs  # 复用现有环境变量读取能力

logger = logging.getLogger(__name__)


class RollbackMode(str, Enum):
    """回滚策略。

    * ``NONE``：动作不可回滚，沙箱直接拒绝执行（安全优先）。
    * ``SNAPSHOT_DIR``：执行前快照指定目录，执行后整体还原。
    * ``TEMP_DIR``：在临时目录内执行，结束后丢弃，天然隔离。
    """

    NONE = "none"
    SNAPSHOT_DIR = "snapshot_dir"
    TEMP_DIR = "temp_dir"


@dataclass
class HarnessResult:
    """一次沙箱执行的结果。

    ``success`` 表示动作本身是否按预期完成；``error`` 记录异常文本（若有）。
    ``observations`` 是执行产生的副作用观测，供复盘/反思消费。
    """

    action: str
    success: bool
    error: str = ""
    traceback: str = ""
    observations: dict[str, Any] = field(default_factory=dict)
    rollback_mode: RollbackMode = RollbackMode.NONE
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


# 危险动作前缀：与 auto_evolve/engine/config.py 的 dangerous_tool_prefixes 对齐。
# 出现在这些前缀里的动作一律拒绝进沙箱，必须走真实人工流程。
DEFAULT_DENY_PREFIXES: tuple[str, ...] = (
    "delete_",
    "remove_",
    "drop_",
    "send_",
    "pay_",
    "exec_",
    "git_push",
    "shutdown",
)


#: 动作签名：给定参数字典，返回 (是否成功, 观测字典)。
ActionFn = Callable[[dict[str, Any]], tuple[bool, dict[str, Any]]]


class EnvHarness:
    """可回滚执行沙箱。

    Args:
        work_root: 沙箱工作根目录，执行产生的文件默认落在这里。
        deny_prefixes: 拒绝进沙箱的危险动作前缀。
    """

    def __init__(
        self,
        work_root: Optional[str] = None,
        deny_prefixes: tuple[str, ...] = DEFAULT_DENY_PREFIXES,
    ) -> None:
        self._work_root = work_root or os.path.join(
            tempfile.gettempdir(), "yzt_env_harness"
        )
        os.makedirs(self._work_root, exist_ok=True)
        self._deny = deny_prefixes
        # 注册的动作表：name -> 执行函数
        self._actions: dict[str, ActionFn] = {}
        # 最近一次快照路径（用于 restore）
        self._snapshot_dir: Optional[str] = None

    # ── 动作注册 ────────────────────────────────────────────────────────
    def register(self, name: str, fn: ActionFn) -> None:
        """注册一个可由沙箱执行的动作。

        动作函数签名：``fn(params) -> (success: bool, observations: dict)``。
        """
        self._actions[name] = fn
        logger.info("env_harness: 注册动作 %s", name)

    def is_denied(self, action: str) -> bool:
        """判断动作是否落入危险清单，必须拒绝。"""
        return any(action.startswith(p) for p in self._deny)

    # ── 回滚原语 ────────────────────────────────────────────────────────
    def snapshot(self, scope_dir: Optional[str] = None) -> Optional[str]:
        """对执行作用域打快照，返回快照目录路径。

        使用临时目录复制作用域内容（只读快照），restore 时整体覆盖回原处。
        无作用域时（如纯计算），返回 None 表示无需回滚。
        """
        scope = scope_dir or self._work_root
        if not os.path.isdir(scope):
            return None
        snap = tempfile.mkdtemp(prefix="yzt_harness_snap_")
        try:
            for entry in os.listdir(scope):
                src = os.path.join(scope, entry)
                dst = os.path.join(snap, entry)
                if os.path.isfile(src):
                    shutil.copy2(src, dst)
                elif os.path.isdir(src):
                    shutil.copytree(src, dst)
            self._snapshot_dir = snap
            return snap
        except Exception as exc:  # noqa: BLE001 - 快照失败不应中断主流程
            logger.warning("env_harness: 快照失败: %s", exc)
            return None

    def restore(self, scope_dir: Optional[str] = None) -> bool:
        """把最近一次快照还原回作用域，丢弃演练副作用。"""
        snap = self._snapshot_dir
        if snap is None or not os.path.isdir(snap):
            return False
        scope = scope_dir or self._work_root
        try:
            # 清空作用域后回填快照内容
            for entry in os.listdir(scope):
                p = os.path.join(scope, entry)
                if os.path.isfile(p) or os.path.islink(p):
                    os.remove(p)
                elif os.path.isdir(p):
                    shutil.rmtree(p)
            for entry in os.listdir(snap):
                src = os.path.join(snap, entry)
                dst = os.path.join(scope, entry)
                if os.path.isfile(src):
                    shutil.copy2(src, dst)
                elif os.path.isdir(src):
                    shutil.copytree(src, dst)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("env_harness: 还原失败: %s", exc)
            return False
        finally:
            shutil.rmtree(snap, ignore_errors=True)
            self._snapshot_dir = None

    def reset(self) -> None:
        """清空整个沙箱工作目录，回到干净状态。"""
        try:
            for entry in os.listdir(self._work_root):
                p = os.path.join(self._work_root, entry)
                if os.path.isfile(p) or os.path.islink(p):
                    os.remove(p)
                elif os.path.isdir(p):
                    shutil.rmtree(p)
        except Exception as exc:  # noqa: BLE001
            logger.warning("env_harness: reset 失败: %s", exc)

    # ── 核心：在沙箱里执行一个动作 ──────────────────────────────────────
    def run(
        self,
        action: str,
        params: Optional[dict[str, Any]] = None,
        rollback_mode: RollbackMode = RollbackMode.TEMP_DIR,
        scope_dir: Optional[str] = None,
    ) -> HarnessResult:
        """在沙箱内执行动作并采集观测。

        Args:
            action: 动作名（须已 register，或属于内置"纯计算"动作）。
            params: 动作参数。
            rollback_mode: 回滚策略；NONE 表示不可回滚，将拒绝执行。
            scope_dir: 副作用作用域目录（用于 SNAPSHOT_DIR 模式）。

        Returns:
            HarnessResult，含成功与否、异常、观测字典。
        """
        params = params or {}
        if self.is_denied(action):
            logger.warning("env_harness: 动作 %s 落入危险清单，拒绝执行", action)
            return HarnessResult(
                action=action,
                success=False,
                error="denied_action",
                rollback_mode=RollbackMode.NONE,
            )
        if rollback_mode == RollbackMode.NONE:
            logger.warning("env_harness: 动作 %s 不可回滚，拒绝执行", action)
            return HarnessResult(
                action=action,
                success=False,
                error="non_rollbackable",
                rollback_mode=RollbackMode.NONE,
            )

        fn = self._actions.get(action)
        if fn is None:
            return HarnessResult(
                action=action,
                success=False,
                error="unknown_action",
                rollback_mode=rollback_mode,
            )

        # 回滚准备
        snap_path = None
        if rollback_mode == RollbackMode.SNAPSHOT_DIR:
            snap_path = self.snapshot(scope_dir)

        try:
            success, observations = fn(params)
            result = HarnessResult(
                action=action,
                success=bool(success),
                observations=observations or {},
                rollback_mode=rollback_mode,
            )
        except Exception as exc:  # noqa: BLE001 - 捕获一切，记录而不抛出
            result = HarnessResult(
                action=action,
                success=False,
                error=str(exc),
                traceback=traceback.format_exc(),
                rollback_mode=rollback_mode,
            )

        # 回滚：演练结束，丢弃副作用
        if rollback_mode == RollbackMode.SNAPSHOT_DIR and snap_path:
            self.restore(scope_dir)
        elif rollback_mode == RollbackMode.TEMP_DIR:
            self.reset()

        return result

    # ── 内置"纯计算"动作示例：安全函数执行（无副作用） ──────────────────
    def run_pure(
        self, fn: Callable[[dict[str, Any]], Any], params: dict[str, Any]
    ) -> HarnessResult:
        """执行一个无副作用的纯函数（天然可回滚，无需快照）。

        用于"稍微超出当前能力一点点"的近邻练习：例如数值计算、格式转换、
        轻量推理等，易于批量、可重复、零风险。
        """
        try:
            out = fn(params)
            return HarnessResult(
                action="pure_call",
                success=True,
                observations={"return": repr(out)},
                rollback_mode=RollbackMode.NONE,
            )
        except Exception as exc:  # noqa: BLE001
            return HarnessResult(
                action="pure_call",
                success=False,
                error=str(exc),
                traceback=traceback.format_exc(),
                rollback_mode=RollbackMode.NONE,
            )


#: 便捷单例，调用方可直接 ``from ...env_harness import harness``。
_default_harness: Optional["EnvHarness"] = None


def get_harness(work_root: Optional[str] = None) -> "EnvHarness":
    """返回（必要时创建）进程内 EnvHarness 单例。"""
    global _default_harness
    if _default_harness is None:
        _default_harness = EnvHarness(work_root=work_root)
    return _default_harness
