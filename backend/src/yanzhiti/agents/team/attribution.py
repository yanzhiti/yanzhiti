# -*- coding: utf-8 -*-
"""per-role 结果归因 —— 方案 B 第 2 层，也是整个协同层里 ROI 最高的一项。

## 为什么必须做

现有反馈信号（含上层 ``feedback.py`` 的 D1/A1/B1）都是**会话级**的：
一条"这个方案不行"会落在整场会话上。单 agent 时代这没问题——
会话里就一个人，锅是他的。

多智能体一上规模，会话级反馈会导致两个必现的退化：

1. **全员连坐**：一句批评同时扣掉 5 个成员的分数，其中 4 个是无辜的
2. **信号被平均**：批评被摊薄到 1/5，谁都觉不出疼，**谁都不会改**

结果是"团队越用越平庸"，而且查不出原因。

## 本模块做什么

把反馈解析成 **per-member 评估**，只更新相关角色：

    用户反馈 → 归因到具体成员（带权重与理由）→ 只更新这些成员
                                              ↓
                              反复出现的 lesson → 提升为共享 playbook

## 归因器可注入

:func:`attribute` 接受可选的 ``attributer`` 回调：
``(feedback, members) -> {member_id: weight}``。
不传时使用**按贡献权重等比分配**的确定性回退——保证无 LLM 也能跑通，
且行为可预测、可测试。
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .store import get_store, now

logger = logging.getLogger(__name__)

# 反馈分值归一化到 [-1, 1]
SCORE_MIN = -1.0
SCORE_MAX = 1.0

# lesson 出现多少次才提升为共享 playbook
PLAYBOOK_THRESHOLD = 3


@dataclass
class Attribution:
    """一条归因记录。"""

    member_id: str
    weight: float
    score: float  # 该成员实际承担的分值 = 原分值 × weight
    rationale: str = ""
    task_id: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "member_id": self.member_id,
            "weight": round(self.weight, 4),
            "score": round(self.score, 4),
            "rationale": self.rationale,
            "task_id": self.task_id,
        }


@dataclass
class MemberProfile:
    """成员画像——归因信号的累积结果，供路由/选人使用。"""

    member_id: str
    score_sum: float = 0.0
    feedback_count: int = 0
    lessons: list[str] = field(default_factory=list)

    @property
    def mean_score(self) -> float:
        """平均得分；无反馈时为 0.0（中性，不惩罚新人）。"""
        if self.feedback_count == 0:
            return 0.0
        return self.score_sum / self.feedback_count

    def to_dict(self) -> dict:
        return {
            "member_id": self.member_id,
            "mean_score": round(self.mean_score, 4),
            "feedback_count": self.feedback_count,
            "lessons": self.lessons[-5:],
        }


# ------------------------------------------------------------------ 贡献记录


def record_contribution(
    team_id: str,
    task_id: str,
    member_id: str,
    weight: float = 1.0,
) -> None:
    """记录某成员对某任务的贡献权重（归因的分配依据）。

    Args:
        team_id (`str`): 团队标识。
        task_id (`str`): 任务 id。
        member_id (`str`): 成员 id。
        weight (`float`): 贡献权重，建议归一化到 ``(0, 1]``。
    """
    get_store().execute(
        "INSERT INTO attributions "
        "(team_id, task_id, member_id, weight, score, feedback, rationale, "
        " created_at) VALUES (?,?,?,?,0,NULL,'contribution',?)",
        (team_id, task_id, member_id, float(weight), now()),
    )


def _contributors(team_id: str, task_id: Optional[str]) -> list[tuple[str, float]]:
    """取任务的贡献者及权重；无显式贡献记录时返回空。"""
    if task_id:
        rows = get_store().query(
            "SELECT member_id, weight FROM attributions "
            "WHERE team_id=? AND task_id=? AND rationale='contribution'",
            (team_id, task_id),
        )
    else:
        rows = get_store().query(
            "SELECT member_id, weight FROM attributions "
            "WHERE team_id=? AND rationale='contribution'",
            (team_id,),
        )
    if not rows:
        return []
    agg: dict[str, float] = {}
    for r in rows:
        agg[r["member_id"]] = agg.get(r["member_id"], 0.0) + float(r["weight"])
    return list(agg.items())


# ------------------------------------------------------------------ 归因


def attribute(
    team_id: str,
    feedback: str,
    score: float,
    *,
    task_id: Optional[str] = None,
    members: Optional[list[str]] = None,
    attributer: Optional[Callable[[str, list[str]], dict[str, float]]] = None,
    rationale: str = "",
) -> list[Attribution]:
    """把一条反馈归因到具体成员，落库并返回归因明细。

    Args:
        team_id (`str`): 团队标识。
        feedback (`str`): 用户反馈原文。
        score (`float`): 反馈分值，会被裁剪到 ``[-1, 1]``。
        task_id (`str`, optional): 关联任务；给出时按贡献权重分配。
        members (`list[str]`, optional): 候选成员；缺省用贡献者列表。
        attributer (`callable`, optional): ``(feedback, members) -> {mid: weight}``。
            用于接入 LLM 做语义归因；不传则按贡献权重等比分配。
        rationale (`str`, optional): 归因理由（LLM 归因时填入）。

    Returns:
        `list[Attribution]`: 每个被归因成员的明细。
    """
    clamped = max(SCORE_MIN, min(SCORE_MAX, float(score)))
    pairs = _contributors(team_id, task_id)
    candidate = members or [m for m, _ in pairs] or []

    if not candidate:
        logger.warning(
            "attribute: no contributors for team=%s task=%s; feedback dropped",
            team_id,
            task_id,
        )
        return []

    weights: dict[str, float] = {}
    note = rationale
    if attributer is not None:
        try:
            raw = attributer(feedback, candidate) or {}
            for mid, w in raw.items():
                if mid in candidate:
                    try:
                        weights[mid] = max(0.0, float(w))
                    except (TypeError, ValueError):
                        continue
        except Exception as e:  # noqa: BLE001 - 归因器失败不应吞掉反馈
            logger.warning("attribute: attributer failed: %s", e)
            weights = {}
    if not weights:
        # 回退：按贡献权重等比分配
        if pairs:
            total = sum(w for _, w in pairs) or 1.0
            weights = {m: w / total for m, w in pairs if m in candidate}
        else:
            even = 1.0 / len(candidate)
            weights = {m: even for m in candidate}
        if not note:
            note = "fallback: proportional to contribution weight"

    total_w = sum(weights.values()) or 1.0
    results: list[Attribution] = []
    ts = now()
    for mid, w in weights.items():
        if w <= 0:
            continue
        norm_w = w / total_w
        item = Attribution(
            member_id=mid,
            weight=norm_w,
            score=clamped * norm_w,
            rationale=note,
            task_id=task_id,
        )
        results.append(item)
        get_store().execute(
            "INSERT INTO attributions "
            "(team_id, task_id, member_id, weight, score, feedback, "
            " rationale, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (team_id, task_id, mid, norm_w, item.score, feedback, note, ts),
        )

    logger.info(
        "attributed feedback to %d member(s) in team=%s (score=%.2f)",
        len(results),
        team_id,
        clamped,
    )
    return results


# ------------------------------------------------------------------ 画像


def member_profile(member_id: str) -> MemberProfile:
    """读取成员画像（累计归因结果）。"""
    row = get_store().query_one(
        "SELECT COALESCE(SUM(score),0) AS s, COUNT(*) AS c "
        "FROM attributions WHERE member_id=? AND rationale!='contribution'",
        (member_id,),
    )
    rows = get_store().query(
        "SELECT feedback FROM attributions WHERE member_id=? "
        "AND rationale!='contribution' AND feedback IS NOT NULL "
        "ORDER BY created_at DESC LIMIT 10",
        (member_id,),
    )
    return MemberProfile(
        member_id=member_id,
        score_sum=float(row["s"]) if row else 0.0,
        feedback_count=int(row["c"]) if row else 0,
        lessons=[r["feedback"] for r in rows if r["feedback"]],
    )


def team_profiles(team_id: str) -> list[MemberProfile]:
    """团队全部成员的画像，按均分降序——供选人/路由加权。"""
    rows = get_store().query(
        "SELECT DISTINCT member_id FROM attributions WHERE team_id=? "
        "AND rationale!='contribution'",
        (team_id,),
    )
    profiles = [member_profile(r["member_id"]) for r in rows]
    profiles.sort(key=lambda p: p.mean_score, reverse=True)
    return profiles


def routing_weights(team_id: str, *, floor: float = 0.5) -> dict[str, float]:
    """把归因结果转成路由权重，供稀疏激活/选人时加权。

    均分 ``[-1,1]`` 线性映射到 ``[floor, 2-floor]``（关于 1.0 对称）：
    - 均分 +1 → 权重 ``2-floor``（默认 1.5）
    - 均分  0 → 权重 ``1.0``（中性，新人不被惩罚）
    - 均分 -1 → 权重 ``floor``（默认 0.5，**不归零**——保留翻身机会）

    Args:
        team_id (`str`): 团队标识。
        floor (`float`): 最低权重，默认 0.5。

    Returns:
        `dict[str, float]`: ``{member_id: weight}``。
    """
    span = 2.0 - 2.0 * floor
    return {
        p.member_id: floor + ((p.mean_score + 1.0) / 2.0) * span
        for p in team_profiles(team_id)
    }


# ------------------------------------------------------------------ Playbook


def promote_playbook(
    scope: str,
    lesson: str,
    *,
    title: Optional[str] = None,
) -> Optional[str]:
    """把反复出现的 lesson 提升为共享 playbook。

    同一 lesson 累计达到 :data:`PLAYBOOK_THRESHOLD` 次才提升——
    避免单次偶发反馈被当成普适原则写进团队资产。

    Args:
        scope (`str`): 作用域（如团队 id、角色名、``global``）。
        lesson (`str`): 经验条目。
        title (`str`, optional): 标题；缺省取 lesson 前 24 字。

    Returns:
        `str | None`: playbook id；未达阈值返回 ``None``（已递增计数）。
    """
    key = lesson.strip()
    if not key:
        return None
    pid = uuid.uuid5(uuid.NAMESPACE_URL, f"playbook:{scope}:{key}").hex[:16]
    ts = now()
    store = get_store()
    with store.transaction() as conn:
        row = conn.execute(
            "SELECT hit_count FROM playbooks WHERE id=?", (pid,)
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO playbooks "
                "(id, scope, title, content, hit_count, created_at, updated_at) "
                "VALUES (?,?,?,?,1,?,?)",
                (pid, scope, (title or key[:24]), key, ts, ts),
            )
            return None  # 首次出现，尚未达到阈值
        new_count = int(row["hit_count"]) + 1
        conn.execute(
            "UPDATE playbooks SET hit_count=?, updated_at=? WHERE id=?",
            (new_count, ts, pid),
        )
        return pid if new_count >= PLAYBOOK_THRESHOLD else None


def get_playbooks(scope: str, *, min_hits: int = PLAYBOOK_THRESHOLD) -> list[dict]:
    """读取某作用域下已达阈值的 playbook（新成员入职即继承）。"""
    rows = get_store().query(
        "SELECT * FROM playbooks WHERE scope=? AND hit_count>=? "
        "ORDER BY hit_count DESC, updated_at DESC",
        (scope, min_hits),
    )
    return [
        {
            "id": r["id"],
            "scope": r["scope"],
            "title": r["title"],
            "content": r["content"],
            "hit_count": int(r["hit_count"]),
            "updated_at": r["updated_at"],
        }
        for r in rows
    ]


def playbook_prompt(scope: str, *, limit: int = 5) -> str:
    """把 playbook 渲染成可直接注入 system prompt 的片段。"""
    books = get_playbooks(scope)[:limit]
    if not books:
        return ""
    lines = ["## 团队经验手册（继承自已往项目，请遵守）"]
    for i, b in enumerate(books, 1):
        lines.append(f"{i}. {b['content']}")
    return "\n".join(lines)


__all__ = [
    "PLAYBOOK_THRESHOLD",
    "Attribution",
    "MemberProfile",
    "attribute",
    "get_playbooks",
    "member_profile",
    "playbook_prompt",
    "promote_playbook",
    "record_contribution",
    "routing_weights",
    "team_profiles",
]
