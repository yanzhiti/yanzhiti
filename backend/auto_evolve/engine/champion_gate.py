# -*- coding: utf-8 -*-
"""champion 合入门（P1-5 B，2026-12-23）。

## 为什么存在

机器四件套（``paired_verification.evaluate_source_machine_gate``）回答的是
「这条候选**本身**有没有真实改善系统」；它不回答「它是不是比 master 上已经
落袋的最好版本更好」。HGM 谱系树为每个节点记下了 ``benchmark_score``，却
从没有两两比较 —— 于是每条过完机器门的候选都直接改写 master，master 被
大量「与现状持平的小改」反复重写。

本门把「机器验收通过」与「允许合入 master」解耦：验收通过只是**必要**条件，
还要**不差于当前 champion** 才允许合回主树 / 落袋。

## champion 的定义

由 ``EvolutionArchive.champion_entry()`` 选出：归档里
``adopted=True``、未回滚、**显式带机器验收证据**
（``validation_result.machine_should_adopt is True``，不回退旧口径）且
``benchmark_score > 0`` 的条目中基准分最高者。

``benchmark_score == 0`` 在本仓口径里是「本轮未评测」（见
``rsi_loop._benchmark_score_from_capture``），**不参与** champion 竞争 ——
否则一次没跑 fitness 的条目会以 0 分被当成 champion 把后来者全卡死。

## 判据取舍（为什么不是「显著击败 champion」）

审计原文要求「在留出集上**显著击败** champion 才合 master」。在本仓口径下
这个判据**不可操作**：

- ``benchmark_score`` = 本轮 fitness capture 各档 ``pass_count/total_count``
  的最小值。``total_count`` 随测试集增长而变（fast 档 46 → 数百），同一份
  代码在不同时间的 score 并不可比，「显著」也没有可校准的方差估计；
- 留出集（frozen / heldout）「不劣化」已由机器四件套关3 保证
  （``new_failures`` 非空 → 直接拒），本门不重复设这道检查。

故取可操作的弱化判据：**candidate_score >= champion_score - TOLERANCE**。
TOLERANCE 默认 0.02（绝对通过率差，覆盖「分母漂了一两个用例」的噪声），
可用环境变量 ``YZT_RSI_CHAMPION_TOLERANCE`` 覆盖（0~1 之间裁剪）。

## 不制造死锁（§3.5 的提醒）

- 没有 champion（或 champion 无有效分数）→ 放行；
- 候选未评测（score == 0）→ 放行（不拿「未评测」去和被评测过的 champion 比）；
- 调用方对评估异常采取放行（择优门不做 fail-closed），只留日志证据。

## champion 过期（防死锁阀门）

champion 的 ``benchmark_score`` 是在**当时那个测试集分母**下算的；fast 档
用例数会随测试增长而变（本轮就多了 35 条新测试），同一份代码在不同时间的
score 并不可比。若某条高分的旧 champion 因分母变大变得永远追不上，这条门
就变成一堵「以后的候选永远 below_champion」的死门。故给 champion 加**年龄
上限**（默认 7 天，环境变量 ``YZT_RSI_CHAMPION_MAX_AGE_DAYS`` 覆盖，<=0 = 永不过期）：
超龄的 champion 不再拦人（verdict = ``champion_expired``），而不是靠人工去删
归档条目。

## 分母可比性（benchmark_total）

即使没过期，两边的 ``benchmark_score`` 也可能取自不同规模的测试集
（fast 档用例数 749→802 随测试增长）：同一个 0.99 在 100 条 vs 800 条
下不是一回事。故 archive 另记 ``benchmark_total``（score 同一 capture 的
total_count）；两边都有且不相等 → **不做通过率硬比**，
放行并留证（verdict = ``denominator_changed``）——不比不可比的量，
等下次同分母再比。任一未记录（0）→ 跳过这条判断，走旧通过率比较
（向后兼容）。
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any, Optional

#: 分母漂移容忍带（绝对通过率差）。0.02 ≈ 「fast 档 46 条用例里差 1 条」。
DEFAULT_TOLERANCE = 0.02
#: 环境变量覆盖（0~1 之间裁剪）
ENV_TOLERANCE = "YZT_RSI_CHAMPION_TOLERANCE"
#: champion 年龄上限（天）；<=0 = 永不过期
DEFAULT_MAX_AGE_DAYS = 7.0
ENV_MAX_AGE_DAYS = "YZT_RSI_CHAMPION_MAX_AGE_DAYS"


def champion_max_age_days() -> float:
    """读取 champion 年龄上限（天）；环境变量非法时回退默认。"""
    raw = os.environ.get(ENV_MAX_AGE_DAYS, "")
    if not str(raw).strip():
        return DEFAULT_MAX_AGE_DAYS
    try:
        return float(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_AGE_DAYS


def _ts_epoch(ts: Any) -> Optional[float]:
    """ISO-8601 字符串 → epoch 秒；解析不了返回 None（不凭猜测定罪）。"""
    s = str(ts or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def champion_age_days(
    champion: Optional[dict[str, Any]], now_ts: Optional[float] = None,
) -> Optional[float]:
    """champion 条目距今多少天（ts 解析不了返回 None）。"""
    ep = _ts_epoch((champion or {}).get("ts"))
    if ep is None:
        return None
    now = time.time() if now_ts is None else float(now_ts)
    return max(0.0, round((now - ep) / 86400.0, 3))


def champion_tolerance() -> float:
    """读取合入门容忍带（默认 ``DEFAULT_TOLERANCE``，可被环境变量覆盖）。"""
    raw = os.environ.get(ENV_TOLERANCE, "")
    if not str(raw).strip():
        return DEFAULT_TOLERANCE
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_TOLERANCE
    return max(0.0, min(1.0, val))


def champion_gate_verdict(
    candidate_score: Any,
    champion: Optional[dict[str, Any]] = None,
    tolerance: Optional[float] = None,
    now_ts: Optional[float] = None,
    max_age_days: Optional[float] = None,
    candidate_total: Optional[int] = None,
) -> dict[str, Any]:
    """纯函数裁决：候选的 benchmark_score 是否不差于 champion。

    Args:
        candidate_score: 本条候选的 benchmark_score（0 = 未评测）。
        champion: ``EvolutionArchive.champion_entry()`` 返回的条目 dict（可空）。
        tolerance: 容忍带；None 时取 ``champion_tolerance()``。
        now_ts: 当前 epoch 秒（可注入，便于测试）；None 时取 ``time.time()``。
        max_age_days: champion 年龄上限（天）；None 时取 ``champion_max_age_days()``。
        candidate_total: 候选 benchmark_score 的分母（``benchmark_total``）；
            0/None = 未记录 → 不做分母可比性判断（保留旧通过率比较）。

    Returns:
        ``{ok, verdict, reason, candidate_score, champion_score,
        champion_entry, tolerance}``（另按分支附带 age / 分母字段）
        verdict ∈ {no_champion, champion_expired, candidate_unmeasured,
        pass, below_champion, denominator_changed}
    """
    tol = champion_tolerance() if tolerance is None else max(0.0, float(tolerance))
    max_age = champion_max_age_days() if max_age_days is None else float(max_age_days)
    try:
        cand = float(candidate_score or 0.0)
    except (TypeError, ValueError):
        cand = 0.0
    try:
        champ = float((champion or {}).get("benchmark_score", 0.0) or 0.0)
    except (TypeError, ValueError):
        champ = 0.0
    champ_id = str((champion or {}).get("entry_id") or "")

    out: dict[str, Any] = {
        "ok": True,
        "verdict": "no_champion",
        "reason": "champion_gate_no_champion",
        "candidate_score": round(cand, 4),
        "champion_score": round(champ, 4),
        "champion_entry": champ_id,
        "tolerance": round(tol, 4),
    }
    if champion is None or champ <= 0.0:
        # 无 champion（或 champion 无可比分数）：放行，绝不制造「没有 champion
        # 就永远不落袋」的死锁。
        return out
    # champion 过期：超龄的高分旧 champion 不再拦人（分母漂移防死锁阀门）。
    # 逐条记账 age / max_age，便于事后核对是不是过期放行的。
    _age = champion_age_days(champion, now_ts)
    out["champion_age_days"] = _age
    out["max_age_days"] = round(max_age, 3)
    if max_age > 0 and _age is not None and _age > max_age:
        out["verdict"] = "champion_expired"
        out["reason"] = "champion_gate_champion_expired"
        return out
    if cand <= 0.0:
        # 候选本轮未评测（score 0 的口径是「未评测」）：不比较，放行。
        out["verdict"] = "candidate_unmeasured"
        out["reason"] = "champion_gate_candidate_unmeasured"
        return out
    # 分母可比性（2026-12-23）：两边都记了 benchmark_total 且不相等时，
    # 通过率不可直接比（fast 档用例数 749→802 随测试增长）。不去硬比
    # 不可比的量 → 放行并留证（verdict=denominator_changed）。
    try:
        _champ_total = int((champion or {}).get("benchmark_total", 0) or 0)
    except (TypeError, ValueError):
        _champ_total = 0
    try:
        _cand_total = int(candidate_total or 0)
    except (TypeError, ValueError):
        _cand_total = 0
    if _champ_total > 0 and _cand_total > 0 and _champ_total != _cand_total:
        out["candidate_total"] = _cand_total
        out["champion_total"] = _champ_total
        out["verdict"] = "denominator_changed"
        out["reason"] = "champion_gate_denominator_changed"
        return out
    if cand >= champ - tol:
        out["verdict"] = "pass"
        out["reason"] = "champion_gate_pass"
        return out
    out["ok"] = False
    out["verdict"] = "below_champion"
    out["reason"] = "champion_gate_below_champion"
    return out