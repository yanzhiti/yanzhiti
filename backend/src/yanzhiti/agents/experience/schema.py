# -*- coding: utf-8 -*-
"""Experience data models — pure dataclasses, zero dependencies beyond stdlib.

**战略归属**：本模块是「数据 → 知识 → 记忆」蒸馏链的**数据层**（对齐华为
《智能世界2035》命题3「因果准确、溯源可信的记忆」）。它同时承载两条来自
Agent Lightning 的借鉴：

  · **训练就绪的精确捕获**（``model_version`` / ``prompt_exact`` / ``response_exact``
    / ``token_ids`` / ``logprobs``）——对齐其 API Gateway 旁路记录 token_ids+logprobs
    的做法，从源头避免 **retokenization drift**，为未来离线蒸馏/微调预留**精确样本**。
    注意：``token_ids``/``logprobs`` 目前只是**管线预留位**（本仓无 tokenizer 直连），
    在无从获取时保持空，绝不伪造。
  · **两级经验粒度**（``granularity`` = ``transition`` | ``trajectory``）——对齐其
    ``trace_aggregator.level``：``transition`` 是「一次工具步 = 一行」（细粒度信用），
    ``trajectory`` 是「整个任务 = 一行」（可复用）。``as_transitions()`` 让已有
    trajectory 记录**无需额外落盘**即可派生出 transition 级视图。

另有**防刷分**基础：``reward_source`` + ``corroborate_outcome()`` 让"任务是否成功"
由**外部可验证证据（真实工具轨迹）**佐证，而不是只信自报。
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum


class TaskOutcome(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"  # some tools worked, some failed


class Granularity(str, Enum):
    """经验粒度（对齐 Agent Lightning 的 trace_aggregator.level）。

    - ``TRANSITION``：一次工具步 = 一条经验（细粒度信用/证据）
    - ``TRAJECTORY``：整个任务 = 一条经验（可复用/可蒸馏）
    """

    TRANSITION = "transition"
    TRAJECTORY = "trajectory"


class RewardSource(str, Enum):
    """奖励/结果的证据来源（防刷分）。

    - ``EXTERNAL``     ：有外部可验证证据（真实工具轨迹佐证，且与结论一致）
    - ``PARTIAL``      ：部分佐证（结论成功但轨迹含失败步）
    - ``UNVERIFIABLE`` ：无可验证轨迹，但也不被反驳（如纯推理任务）
    - ``SELF_REPORT``  ：**仅自报，且被轨迹反驳**（声称成功但所有工具步都失败）
    """

    EXTERNAL = "external"
    PARTIAL = "partial"
    UNVERIFIABLE = "unverifiable"
    SELF_REPORT = "self_report"


@dataclass
class ToolStep:
    """A single tool invocation within a task run."""
    tool_name: str
    params: dict  # key params (sanitised, no secrets)
    outcome: str  # "success" | "error"
    error_summary: str = ""
    duration_ms: float = 0.0


@dataclass
class ExperienceRecord:
    """One complete task-run record.

    Key design: ``task_signature`` is a stable hash of intent + task_type,
    allowing "similar task" lookup without exact-match constraint.
    """

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # ---- Task identity ----
    task_signature: str = ""       # stable hash(md5(intent_summary|task_type))
    intent_summary: str = ""       # one-line intent (LLM-generated at collect time)
    task_type: str = ""            # auto-classified: "news" / "web_search" / ...
    user_query: str = ""           # original user message (truncated to 256 chars)

    # ---- Outcome ----
    outcome: TaskOutcome = TaskOutcome.FAILURE
    model_tier: str = "small"      # "small" | "large"
    model_name: str = ""           # e.g. "openfugu-conductor-3b"

    # ---- Tool trace ----
    tool_steps: list[ToolStep] = field(default_factory=list)

    # ---- Success path ----
    successful_tool_sequence: list[str] = field(default_factory=list)
    key_params: dict = field(default_factory=dict)  # key params that made it work

    # ---- Failure lessons ----
    failed_tools: list[str] = field(default_factory=list)
    failure_reason: str = ""
    workaround: str = ""  # how it was eventually resolved (if at all)

    # ---- Life-cycle (G7 touch / mark_used / decay) ----
    uses: int = 0
    successes: int = 0
    priority: float = 1.0
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)

    # ---- 启发② 结构化隐藏推理链（默认关闭，由 reasoning_trace 模块写回） ----
    reasoning_trace: list = field(default_factory=list)  # List[Dict[phase,text,outcome_correct]]

    # ---- 借鉴② 训练就绪的精确捕获（默认空；由 collector.capture_model_exchange 填充）----
    # 目的：对齐 Agent Lightning 的 Gateway 旁路捕获（token_ids + logprobs），
    # 从源头避免再分词漂移，为未来离线蒸馏/微调预留**精确样本**。
    # token_ids / logprobs 为管线预留位：在能拿到 tokenizer 之前保持空，绝不伪造。
    model_version: str = ""        # 精确模型版本标识（复现用）
    prompt_exact: str = ""         # 实际送入模型的 prompt 原文
    response_exact: str = ""       # 模型原始响应（未经后处理）
    token_ids: list = field(default_factory=list)   # [预留] prompt+response 的 token id 序列
    logprobs: list = field(default_factory=list)    # [预留] chosen-token logprob

    # ---- 借鉴③ 两级经验粒度 ----
    granularity: str = Granularity.TRAJECTORY.value

    # ---- 借鉴④ 防刷分：结果证据来源（由 corroborate_outcome 计算/写回）----
    reward_source: str = RewardSource.UNVERIFIABLE.value
    reward_note: str = ""
    # 该 transition 记录所属的父 trajectory（仅 granularity=transition 时有意义）
    parent_id: str = ""

    # ---- internal ----
    _conversation_id: str = ""  # not persisted — for in-memory tracking only

    @staticmethod
    def compute_signature(intent: str, task_type: str) -> str:
        """Stable hash so "similar" tasks collide on lookup."""
        raw = f"{intent.strip().lower()}|{task_type.strip().lower()}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]

    def touch(self) -> None:
        """G7: record a use event (retrieval hit)."""
        self.uses += 1
        self.last_used = time.time()

    def mark_success(self) -> None:
        """G7: record successful reuse."""
        self.successes += 1
        self.priority = min(10.0, self.priority + 0.5)

    def decay(self, factor: float = 0.95) -> None:
        """G7: periodic decay of unused entries."""
        self.priority = max(0.05, self.priority * factor)

    # ── 借鉴③ 两级粒度派生 ────────────────────────────────────────
    def as_transitions(self) -> list:
        """Derive one ``transition``-level record per tool step.

        This is the "two-level granularity" view: no extra storage is needed —
        the per-step credit is a deterministic projection of the trajectory
        record. Consumers (e.g. ``ToolHealthTracker.seed_from_records``) use it
        for fine-grained per-tool evidence.
        """
        out: list = []
        for idx, step in enumerate(self.tool_steps or []):
            out.append(
                ExperienceRecord(
                    id=f"{self.id}-t{idx}",
                    task_signature=self.task_signature,
                    intent_summary=self.intent_summary[:128],
                    task_type=self.task_type,
                    user_query=self.user_query[:256],
                    outcome=(
                        TaskOutcome.SUCCESS
                        if getattr(step, "outcome", "") == "success"
                        else TaskOutcome.FAILURE
                    ),
                    model_tier=self.model_tier,
                    model_name=self.model_name,
                    model_version=self.model_version,
                    tool_steps=[step],
                    successful_tool_sequence=(
                        [step.tool_name]
                        if getattr(step, "outcome", "") == "success"
                        else []
                    ),
                    failed_tools=(
                        [] if getattr(step, "outcome", "") == "success"
                        else [step.tool_name]
                    ),
                    failure_reason=getattr(step, "error_summary", "") or "",
                    granularity=Granularity.TRANSITION.value,
                    parent_id=self.id,
                )
            )
        return out

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "task_signature": self.task_signature,
            "intent_summary": self.intent_summary,
            "task_type": self.task_type,
            "user_query": self.user_query[:256],
            "outcome": self.outcome.value,
            "model_tier": self.model_tier,
            "model_name": self.model_name,
            "tool_steps": [
                {
                    "tool_name": s.tool_name,
                    "params": s.params,
                    "outcome": s.outcome,
                    "error_summary": s.error_summary,
                    "duration_ms": s.duration_ms,
                }
                for s in self.tool_steps
            ],
            "successful_tool_sequence": self.successful_tool_sequence,
            "key_params": self.key_params,
            "failed_tools": self.failed_tools,
            "failure_reason": self.failure_reason,
            "workaround": self.workaround,
            "uses": self.uses,
            "successes": self.successes,
            "priority": self.priority,
            "created_at": self.created_at,
            "reasoning_trace": self.reasoning_trace,
            "last_used": self.last_used,
            # 借鉴② 精确捕获（为未来离线蒸馏/微调预留）
            "model_version": self.model_version,
            "prompt_exact": self.prompt_exact,
            "response_exact": self.response_exact,
            "token_ids": self.token_ids,
            "logprobs": self.logprobs,
            # 借鉴③ 两级粒度
            "granularity": self.granularity,
            "parent_id": self.parent_id,
            # 借鉴④ 防刷分
            "reward_source": self.reward_source,
            "reward_note": self.reward_note,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ExperienceRecord":
        return cls(
            id=d.get("id", uuid.uuid4().hex[:12]),
            task_signature=d.get("task_signature", ""),
            intent_summary=d.get("intent_summary", ""),
            task_type=d.get("task_type", ""),
            user_query=d.get("user_query", ""),
            outcome=TaskOutcome(d.get("outcome", "failure")),
            model_tier=d.get("model_tier", "small"),
            model_name=d.get("model_name", ""),
            tool_steps=[
                ToolStep(
                    tool_name=s.get("tool_name", ""),
                    params=s.get("params", {}),
                    outcome=s.get("outcome", "error"),
                    error_summary=s.get("error_summary", ""),
                    duration_ms=s.get("duration_ms", 0.0),
                )
                for s in d.get("tool_steps", [])
            ],
            successful_tool_sequence=d.get("successful_tool_sequence", []),
            key_params=d.get("key_params", {}),
            failed_tools=d.get("failed_tools", []),
            failure_reason=d.get("failure_reason", ""),
            workaround=d.get("workaround", ""),
            uses=d.get("uses", 0),
            successes=d.get("successes", 0),
            priority=d.get("priority", 1.0),
            created_at=d.get("created_at", time.time()),
            last_used=d.get("last_used", time.time()),
            reasoning_trace=d.get("reasoning_trace", []),
            model_version=d.get("model_version", ""),
            prompt_exact=d.get("prompt_exact", ""),
            response_exact=d.get("response_exact", ""),
            token_ids=d.get("token_ids", []),
            logprobs=d.get("logprobs", []),
            granularity=d.get("granularity", Granularity.TRAJECTORY.value),
            parent_id=d.get("parent_id", ""),
            reward_source=d.get("reward_source", RewardSource.UNVERIFIABLE.value),
            reward_note=d.get("reward_note", ""),
        )


# ──────────────────────────────────────────────────────────────────
# 借鉴④ 防刷分：用外部可验证证据佐证任务结果
# ──────────────────────────────────────────────────────────────────


def corroborate_outcome(record: "ExperienceRecord") -> tuple[str, str]:
    """用**外部可验证证据**（本轮真实工具执行轨迹）佐证任务结论。

    对齐 Agent Lightning 的「防刷分」原则：任务是否成功必须来自**外部可验证信号**，
    而不是模型自报。这里的外部信号就是真实工具轨迹（由 ExperienceCollector 从
    agent 的 tool_result 事件流里采集，模型无法伪造）：

        - 成功 + 有成功步 + 无错误步            → ``external``     （轨迹佐证成功）
        - 成功 + 有成功步 + 有错误步            → ``partial``      （局部佐证）
        - 成功 + 无工具步 + 有成功序列          → ``unverifiable`` （无轨迹，但不被反驳）
        - 成功 + 有工具步 + 无一成功步          → ``self_report``  （**被轨迹反驳**，可疑刷分）
        - 失败 + 有错误步                       → ``external``     （轨迹佐证失败）
        - 失败 + 无错误步                       → ``unverifiable`` （无证据，但不被反驳）

    Returns:
        (reward_source, note) —— 可直接写回 ``record.reward_source`` / ``reward_note``。
    """
    steps = list(getattr(record, "tool_steps", []) or [])
    oks = [s for s in steps if getattr(s, "outcome", "") == "success"]
    errs = [s for s in steps if getattr(s, "outcome", "") != "success"]
    outcome = getattr(record, "outcome", None)
    seq = list(getattr(record, "successful_tool_sequence", []) or [])

    if outcome == TaskOutcome.SUCCESS:
        if not steps:
            if seq:
                return (
                    RewardSource.UNVERIFIABLE.value,
                    "无工具轨迹但有成功序列（不可验证，未被反驳）",
                )
            return (
                RewardSource.UNVERIFIABLE.value,
                "无工具轨迹且无成功序列（不可验证）",
            )
        if oks and not errs:
            return (RewardSource.EXTERNAL.value, "成功且全部工具步成功（轨迹佐证）")
        if oks and errs:
            return (RewardSource.PARTIAL.value, "成功但轨迹含失败步（仅局部佐证）")
        # steps exist, none succeeded, yet success was claimed → contradicted
        return (
            RewardSource.SELF_REPORT.value,
            "声称成功但全部工具步失败（**被轨迹反驳，疑似刷分/自报**）",
        )

    if outcome == TaskOutcome.FAILURE:
        if errs:
            return (RewardSource.EXTERNAL.value, "失败且有工具错误证据（轨迹佐证）")
        return (RewardSource.UNVERIFIABLE.value, "失败但无工具错误证据")

    # PARTIAL outcome
    if errs and oks:
        return (RewardSource.PARTIAL.value, "部分成功（轨迹含成功与失败步）")
    if errs:
        return (RewardSource.EXTERNAL.value, "部分/失败且有工具错误证据")
    return (RewardSource.UNVERIFIABLE.value, "部分结论但无工具证据")


def is_externally_corroborated(record: "ExperienceRecord") -> bool:
    """True unless the record's conclusion is **actively contradicted** by its
    own real tool trace (i.e. it would classify as ``SELF_REPORT``).

    Used as the anti-reward-hacking gate before a "success path" becomes an
    injectable artifact (playbook / pseudo-program).

    **Important**: the verdict is **re-derived** from the record's trace on every
    call — it deliberately does NOT trust the stored ``reward_source`` field,
    because that field is only written back by the collector. Reading it here
    would let a record whose field was never written (or was tampered with) slip
    through the gate — a silent false-green.
    """
    src, _ = corroborate_outcome(record)
    return src != RewardSource.SELF_REPORT.value


__all__ = [
    "TaskOutcome",
    "Granularity",
    "RewardSource",
    "ToolStep",
    "ExperienceRecord",
    "corroborate_outcome",
    "is_externally_corroborated",
]
