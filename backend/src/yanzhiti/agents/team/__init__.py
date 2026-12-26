"""多智能体协同交付核心件。

四个零件（对应方案 A 的三件补丁 + 方案 B 第 2 层）：

===========================  ==========================================
:mod:`.claim`                任务原子认领 + 依赖 DAG（防重复劳动）
:mod:`.freshness`            seen-cursor 闸门（拦截陈旧回复）
:mod:`.cost_ledger`          统一成本账本 + 预算熔断
:mod:`.attribution`          per-role 结果归因 + 共享 playbook
:mod:`.confidence`           跨 Agent 误差传播协议（P2-任务 2）
===========================  ==========================================

第 5 个零件 :mod:`.confidence` 复用 :mod:`.freshness` 的消息总线，
不引入新传输层：它把每个 Agent 的精度读数压成最小载荷，
让上游"看见"下游的置信度衰减并降低依赖权重。

全部能力**默认关闭**，由 ``YANZHITI_TEAM_COLLAB_ENABLED=1`` 开启。
上层接入点见 :class:`TeamCollab`——它把四个零件收成一个对象，
避免调用方各自去拿 store。

典型用法::

    from yanzhiti.agents.team import TeamCollab

    collab = TeamCollab(team_id=session_id)
    task = collab.claim_next("coder")          # 原子认领
    if task:
        collab.post("coder", "开始处理", seen_seq=collab.cursor("coder"))
        ...
        collab.complete(task["id"], "coder", result=output)
    collab.attribute("方案不可行", -0.8, task_id=task["id"])
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Optional  # noqa: F401 - kept for annotation clarity

from . import attribution as _attribution
from . import claim as _claim
from . import confidence as _confidence
from . import cost_ledger as _ledger
from . import freshness as _freshness
from . import playbook_gate as _playbook_gate
from .attribution import (
    PLAYBOOK_THRESHOLD,
    Attribution,
    MemberProfile,
    attribute,
    get_playbooks,
    member_profile,
    playbook_prompt,
    promote_playbook,
    record_contribution,
    routing_weights,
    team_profiles,
)
from .claim import (
    CLAIMED,
    DONE,
    FAILED,
    PENDING,
    claim_next,
    claim_task,
    complete_task,
    create_task,
    fail_task,
    get_task,
    list_runnable,
    list_tasks,
    release_stale,
)
from .confidence import (
    DEFAULT_DECAY_THRESHOLD,
    PROTOCOL_KEY,
    ConfidenceReport,
    DecaySignal,
    adjust_routing_weights,
    apply_to_routing,
    collect,
    confidence_brief,
    decay_signals,
    publish,
    report_from_estimate,
)
from .cost_ledger import (
    BudgetExceeded,
    assert_within_budget,
    breakdown_by_member,
    default_budget,
    estimate_cost,
    member_cost,
    record_call,
    team_cost,
)
from .freshness import (
    StaleWriteError,
    assert_fresh,
    current_seq,
    fetch_since,
    get_cursor,
    guarded_post,
    is_fresh,
    mark_seen,
    post_message,
)
from .gate_observation import (
    GateObservationSink,
    compose_event,
    make_default_sink,
    observation_log_path,
    summarize_observations,
)
from .playbook_gate import (
    ALLOW_ALL,
    GATE_DEGRADED,
    GATE_HEALTHY,
    GATE_UNHEALTHY,
    GateVerdict,
    gate_threshold,
    make_gate,
)
from .playbook_gate import enabled as gate_enabled
from .playbook_gate import evaluate as evaluate_gate
from .store import Store, db_path, dsn, enabled, get_store
from .store import enabled as _store_enabled

logger = logging.getLogger(__name__)


class TeamCollab:
    """团队协同门面：把四个零件收进一个以 ``team_id`` 绑定的对象。

    所有方法在未开启协同开关时仍可安全调用——写入类操作会被记录日志后
    返回"空成功"，不会抛异常，方便上层无条件接线、用环境变量灰度。
    """

    def __init__(self, team_id: str, *, strict: bool = False) -> None:
        self.team_id = team_id
        # strict=True 时，即使全局开关关闭也照常工作（供测试与显式调用）
        self._active = strict or _store_enabled()

    @property
    def active(self) -> bool:
        """当前是否真正启用协同能力。"""
        return self._active

    # -------------------------------------------------------------- 任务

    def create_task(
        self,
        title: str,
        *,
        payload: dict | None = None,
        depends_on: list[str] | None = None,
    ) -> str | None:
        if not self._active:
            return None
        return _claim.create_task(
            self.team_id, title, payload=payload, depends_on=depends_on
        )

    def claim_next(self, member_id: str) -> dict | None:
        if not self._active:
            return None
        return _claim.claim_next(self.team_id, member_id)

    def complete(self, task_id: str, member_id: str, result: Any = None) -> bool:
        if not self._active:
            return False
        return _claim.complete_task(task_id, member_id, result)

    def fail(self, task_id: str, member_id: str, error: str = "") -> bool:
        if not self._active:
            return False
        return _claim.fail_task(task_id, member_id, error)

    def runnable(self) -> list[dict]:
        if not self._active:
            return []
        return _claim.list_runnable(self.team_id)

    def tasks(self, status: str | None = None) -> list[dict]:
        if not self._active:
            return []
        return _claim.list_tasks(self.team_id, status)

    # -------------------------------------------------------------- 消息

    def post(
        self,
        sender: str,
        content: str,
        *,
        seen_seq: int | None = None,
        recipient: str | None = None,
    ) -> dict | None:
        """发消息。给了 ``seen_seq`` 就走 freshness 闸门（可能抛 ``StaleWriteError``）。"""
        if not self._active:
            return None
        if seen_seq is None:
            return _freshness.post_message(
                self.team_id, sender, content, recipient=recipient
            )
        return _freshness.guarded_post(
            self.team_id, sender, content, seen_seq, recipient=recipient
        )

    def cursor(self, member_id: str) -> int:
        if not self._active:
            return 0
        return _freshness.get_cursor(self.team_id, member_id)

    def mark_seen(self, member_id: str, seq: int | None = None) -> int:
        """推进成员已读游标（被 ``StaleWriteError`` 拒绝后先调它再重试）。"""
        if not self._active:
            return 0
        return _freshness.mark_seen(self.team_id, member_id, seq)

    def since(self, member_id: str) -> list[dict]:
        """拉取该成员未读的新消息。"""
        if not self._active:
            return []
        return _freshness.fetch_since(self.team_id, self.cursor(member_id))

    # -------------------------------------------------------------- 成本

    def record(
        self,
        member_id: str,
        model: str,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
    ) -> float:
        if not self._active:
            return 0.0
        return _ledger.record_call(
            member_id,
            model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            team_id=self.team_id,
        )

    def cost(self) -> dict:
        if not self._active:
            return {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0}
        return _ledger.team_cost(self.team_id)

    def breakdown(self) -> list[dict]:
        if not self._active:
            return []
        return _ledger.breakdown_by_member(self.team_id)

    def check_budget(self, limit: float | None = None) -> dict:
        if not self._active:
            return {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cost": 0.0}
        return _ledger.assert_within_budget(self.team_id, limit)

    # -------------------------------------------------------------- 归因

    def contribute(self, task_id: str, member_id: str, weight: float = 1.0) -> None:
        """记录某成员对某任务的贡献权重（归因的分配依据）。"""
        if not self._active:
            return
        _attribution.record_contribution(
            self.team_id, task_id, member_id, weight
        )

    def attribute(
        self,
        feedback: str,
        score: float,
        *,
        task_id: str | None = None,
        members: list[str] | None = None,
        attributer: Callable[[str, list[str]], dict[str, float]] | None = None,
    ) -> list[Attribution]:
        if not self._active:
            return []
        return _attribution.attribute(
            self.team_id,
            feedback,
            score,
            task_id=task_id,
            members=members,
            attributer=attributer,
        )

    def profiles(self) -> list[MemberProfile]:
        if not self._active:
            return []
        return _attribution.team_profiles(self.team_id)

    def playbooks(self) -> list[dict]:
        if not self._active:
            return []
        return _attribution.get_playbooks(self.team_id)

    def playbook_prompt(self, limit: int = 5) -> str:
        if not self._active:
            return ""
        return _attribution.playbook_prompt(self.team_id, limit=limit)

    # -------------------------------------------------- 跨 Agent 置信度（P2-2）

    def publish_confidence(
        self,
        member_id: str,
        estimate: Any,
        *,
        seen_seq: int | None = None,
    ) -> dict | None:
        """上报某成员自己的精度读数（最小载荷，走团队消息总线）。

        ``estimate`` 传 :class:`PrecisionEstimate`（或任何满足其鸭子类型的对象）；
        传 ``None`` 会作为"无可用读数"上报——**沉默必须能被表达**，
        否则上游会把"没数据"误读成"表现良好"。
        """
        if not self._active:
            return None
        report = _confidence.report_from_estimate(member_id, estimate)
        return _confidence.publish(self.team_id, report, seen_seq=seen_seq)

    def confidence(self, *, since_seq: int = 0) -> dict[str, ConfidenceReport]:
        """读出团队内各成员的最新置信度报告。"""
        if not self._active:
            return {}
        return _confidence.collect(self.team_id, since_seq=since_seq)

    def decay(self, *, since_seq: int = 0) -> dict[str, DecaySignal]:
        """各成员的衰减判定（是否该降低依赖）。"""
        if not self._active:
            return {}
        return _confidence.decay_signals(self.team_id, since_seq=since_seq)

    def confidence_brief(self, *, since_seq: int = 0) -> str:
        """衰减提示文本，可直接注入 planner prompt（无衰减时为空串）。"""
        if not self._active:
            return ""
        return _confidence.confidence_brief(self.team_id, since_seq=since_seq)

    def routing_weights_with_confidence(
        self,
        *,
        since_seq: int = 0,
        floor: float = 0.25,
    ) -> dict[str, float]:
        """在归因权重基础上乘上当前置信度衰减。

        与 :meth:`routing_weights` 的区别：那个答"历史表现如何"，
        这个答"**此刻**通道可靠吗"。一个成员可能历史得分高但正在衰减。
        """
        if not self._active:
            return {}
        return _confidence.apply_to_routing(
            self.team_id, since_seq=since_seq, floor=floor
        )

    def playbook_gate(
        self,
        *,
        since_seq: int = 0,
        threshold: float | None = None,
    ) -> Callable[[], GateVerdict]:
        """P3-任务 1：返回"能否据历史成功路径行动"的门控（零参 callable）。

        未激活时返回**恒放行**门控——门控缺失必须等价于"没有意见"，
        而不是"有意见说不行"，否则默认关闭的团队协同会静默禁用经验学习。
        消费方（``ExperienceRetriever``）按鸭子类型只读裁决的
        ``allow`` / ``status`` / ``reason``。
        """
        if not self._active:
            return lambda: ALLOW_ALL
        return _playbook_gate.make_gate(
            self.team_id, since_seq=since_seq, threshold=threshold
        )


__all__ = [
    "ALLOW_ALL",
    "CLAIMED",
    "DEFAULT_DECAY_THRESHOLD",
    "DONE",
    "FAILED",
    "GATE_DEGRADED",
    "GATE_HEALTHY",
    "GATE_UNHEALTHY",
    "PENDING",
    "PLAYBOOK_THRESHOLD",
    "PROTOCOL_KEY",
    "Attribution",
    "BudgetExceeded",
    "ConfidenceReport",
    "DecaySignal",
    "GateObservationSink",
    "GateVerdict",
    "MemberProfile",
    "StaleWriteError",
    "Store",
    "TeamCollab",
    "adjust_routing_weights",
    "apply_to_routing",
    "assert_fresh",
    "assert_within_budget",
    "attribute",
    "breakdown_by_member",
    "claim_next",
    "claim_task",
    "collect",
    "complete_task",
    "compose_event",
    "confidence_brief",
    "create_task",
    "current_seq",
    "db_path",
    "decay_signals",
    "default_budget",
    "dsn",
    "enabled",
    "estimate_cost",
    "evaluate_gate",
    "fail_task",
    "fetch_since",
    "gate_enabled",
    "gate_threshold",
    "get_cursor",
    "get_playbooks",
    "get_store",
    "get_task",
    "guarded_post",
    "is_fresh",
    "list_runnable",
    "list_tasks",
    "make_default_sink",
    "make_gate",
    "mark_seen",
    "member_cost",
    "member_profile",
    "observation_log_path",
    "playbook_prompt",
    "post_message",
    "promote_playbook",
    "publish",
    "record_call",
    "record_contribution",
    "release_stale",
    "report_from_estimate",
    "routing_weights",
    "summarize_observations",
    "team_cost",
    "team_profiles",
]
