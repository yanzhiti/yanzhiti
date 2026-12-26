# -*- coding: utf-8 -*-
"""编辑契约账本（AHE 决策可观测性，2026-12-24）。

论文依据：Agentic Harness Engineering (AHE, arXiv:2604.25850) §3.3
「decision observability」——每一次编辑都是一条**可证伪契约**：提交时附带
自我声明的预测，下一轮用任务级实测结果核销，把「说明理由式自辩」换成
「两轮之间可度量的契约」。

在本仓的投影（预测 → 事实 → 结算）：
- 预测（自评）：``validation_result.should_adopt``（P0 前决定采纳、P0 后
  仅审计保留）与 ``proposal.confidence``（0~1）；
- 事实（机器）：``validation_result.machine_should_adopt``（P0 机器四件套裁决）；
- 结算（四态）：
  · ``confirmed``     —— 自评与机器裁决一致；
  · ``overclaimed``   —— 自评「可采纳」、机器拒（最典型：LLM 自评虚高/空心化）；
  · ``underclaimed``  —— 自评「不可采纳」、机器采纳（保守失分）；
  · ``no_prediction`` —— 任一侧缺失（旧条目 / 未评测）→ 不参与校准统计。
- 账本：``data_dir/edit_contracts.jsonl``（append-only，单行一条 JSON）。
- 消费者（只读，**不参与任何采纳裁决**——契约是观测层，不是新的门）：
  1. ``llm_rsi._build_evolve_prompt`` 的「自评校准」区块（回灌：让模型看到
     自己上几轮预测的命中率 / Brier，而不是无反馈地继续自信）；
  2. ``rsi_loop.status()["edit_contract"]``（仪表盘可见）。

对应 2026-12-23 审计里「LLM 自评 99.5% 为 llm_assessment、采纳靠自评虚高」的
问题：P0 已把采纳权收归机器，但自评**是否诚实**没有任何回执——本模块就是
那张回执。多数方法 no_raise：观测层绝不打断进化。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.edit_contract")

#: 契约结算四态
VERDICT_CONFIRMED = "confirmed"
VERDICT_OVERCLAIMED = "overclaimed"
VERDICT_UNDERCLAIMED = "underclaimed"
VERDICT_NO_PREDICTION = "no_prediction"

#: 账本文件名（data_dir 下）
CONTRACT_FILENAME = "edit_contracts.jsonl"

#: 校准提示最少样本数（低于此数不发提示，避免拿 1~2 条噪声「教育」模型）
MIN_SAMPLES = 10
#: 校准提示默认窗口（最近 N 条记录）
DEFAULT_WINDOW = 60
#: |平均自评置信度 − 实际采纳率| 达到该值才给「过于乐观 / 偏保守」的结论
_GAP_THRESHOLD = 0.25


# ── 纯函数 ────────────────────────────────────────────────────────────

def _as_bool(value: Any) -> Optional[bool]:
    """只接受真 bool；其它（None / 字符串 / 缺字段）一律 None（不猜测）。"""
    return value if isinstance(value, bool) else None


def _as_confidence(value: Any) -> Optional[float]:
    """合法置信度：int/float（排除 bool）且落在 [0,1]；否则 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    if v != v or v < 0.0 or v > 1.0:  # NaN 或越界
        return None
    return v


def settle_contract(entry: dict) -> dict:
    """把一条 archive 条目结算为契约记录（纯函数，无 IO）。

    Args:
        entry: ``ArchiveEntry.to_dict()`` 形态的 dict。

    Returns:
        dict：entry_id / round / ts / target / llm_should_adopt /
        machine_adopted / confidence / brier / verdict。
    """
    if not isinstance(entry, dict):
        entry = {}
    vr = entry.get("validation_result")
    vr = vr if isinstance(vr, dict) else {}
    llm = _as_bool(vr.get("should_adopt"))
    machine = _as_bool(vr.get("machine_should_adopt"))
    if machine is None:
        # 旧条目（P0 前）没有 machine_should_adopt → 用账面 adopted 兜底：
        # 它当时也是执行后的结论（虽受限 LLM 自评，但比没有强）。
        machine = _as_bool(entry.get("adopted"))
    proposal = entry.get("proposal")
    proposal = proposal if isinstance(proposal, dict) else {}
    confidence = _as_confidence(proposal.get("confidence"))
    brier = None
    if confidence is not None and machine is not None:
        brier = round((confidence - float(machine)) ** 2, 4)
    if llm is None or machine is None:
        verdict = VERDICT_NO_PREDICTION
    elif llm == machine:
        verdict = VERDICT_CONFIRMED
    elif llm and not machine:
        verdict = VERDICT_OVERCLAIMED
    else:
        verdict = VERDICT_UNDERCLAIMED
    try:
        rnd = int(entry.get("round") or 0)
    except (TypeError, ValueError):
        rnd = 0
    return {
        "entry_id": str(entry.get("entry_id") or ""),
        "round": rnd,
        "ts": str(entry.get("ts") or ""),
        "target": str(proposal.get("target") or ""),
        "llm_should_adopt": llm,
        "machine_adopted": machine,
        "confidence": confidence,
        "brier": brier,
        "verdict": verdict,
    }


def _llm_claim(record: dict) -> Optional[bool]:
    """还原一条契约记录里「模型自评是否说可采纳」。

    以 ``llm_should_adopt`` 为准；旧记录没这个字段（精简过的行）时按
    verdict 反推：overclaimed=自评说可采纳、underclaimed=自评拒绝、
    confirmed=自评与机器一致（=machine_adopted）。推不出返回 None。
    """
    v = record.get("llm_should_adopt")
    if isinstance(v, bool):
        return v
    verdict = record.get("verdict")
    if verdict == VERDICT_OVERCLAIMED:
        return True
    if verdict == VERDICT_UNDERCLAIMED:
        return False
    if verdict == VERDICT_CONFIRMED:
        m = record.get("machine_adopted")
        return m if isinstance(m, bool) else None
    return None


def summarize_contracts(
    records: list[dict], window: int = DEFAULT_WINDOW
) -> dict:
    """对契约记录做窗口校准统计（纯函数）。

    Args:
        records: 契约记录列表（时间顺序）。
        window: 只统计最近 window 条；<=0 表示全量。

    Returns:
        dict：total / n_predicted / confirmed（自评与机器**一致**的条数，
        含「都拒绝」）/ overclaimed / underclaimed / claimed_adopt（自评说
        「可采纳」的条数）/ claimed_accepted（自评说「可采纳」且机器也采纳的
        条数，llm_adopt_precision 的分子）/ agreement_rate / overclaim_rate /
        llm_adopt_precision / mean_confidence / actual_adopt_rate /
        calibration_gap / brier_mean / n_brier。
    """
    recs = [r for r in (records or []) if isinstance(r, dict)]
    tail = recs[-window:] if (window and window > 0) else recs
    predicted = [
        r for r in tail
        if r.get("verdict") in (
            VERDICT_CONFIRMED, VERDICT_OVERCLAIMED, VERDICT_UNDERCLAIMED,
        )
    ]
    n_pred = len(predicted)
    confirmed = sum(1 for r in predicted if r.get("verdict") == VERDICT_CONFIRMED)
    over = sum(1 for r in predicted if r.get("verdict") == VERDICT_OVERCLAIMED)
    under = sum(1 for r in predicted if r.get("verdict") == VERDICT_UNDERCLAIMED)
    confs = [
        float(r["confidence"]) for r in predicted
        if isinstance(r.get("confidence"), (int, float))
        and not isinstance(r.get("confidence"), bool)
    ]
    briers = [
        float(r["brier"]) for r in predicted
        if isinstance(r.get("brier"), (int, float))
        and not isinstance(r.get("brier"), bool)
    ]
    adopted = sum(1 for r in predicted if r.get("machine_adopted") is True)
    # 自评「可采纳」的条数：必须按模型自评本身数（llm_should_adopt），
    # 不能拿 confirmed（自评=机器的**一致**条数，含「都拒绝」）加 over。
    # 2026-12-24 修：旧口径把「自评也拒、机器也拒」的 confirmed 记进
    # claimed_adopt → 生产归档窗口里 9 条自评可采纳被报成 60 条（98% 命中），
    # 真实是 8/9=89%，且「自评不可采纳」被报成 0 条（实为 51 条）。
    claimed_flags = [_llm_claim(r) for r in predicted]
    claimed = sum(1 for f in claimed_flags if f is True)
    claimed_accepted = sum(
        1 for r, f in zip(predicted, claimed_flags)
        if f is True and r.get("machine_adopted") is True
    )
    stats: dict[str, Any] = {
        "total": len(tail),
        "n_predicted": n_pred,
        "confirmed": confirmed,
        "overclaimed": over,
        "underclaimed": under,
        "claimed_adopt": claimed,
        "claimed_accepted": claimed_accepted,
        "agreement_rate": round(confirmed / n_pred, 4) if n_pred else None,
        "overclaim_rate": round(over / n_pred, 4) if n_pred else None,
        # 自评说「可采纳」的里面，机器真采纳的比例（自评精确率）
        "llm_adopt_precision": (
            round(claimed_accepted / claimed, 4) if claimed else None
        ),
        "mean_confidence": (
            round(sum(confs) / len(confs), 4) if confs else None
        ),
        "actual_adopt_rate": round(adopted / n_pred, 4) if n_pred else None,
        "brier_mean": round(sum(briers) / len(briers), 4) if briers else None,
        "n_brier": len(briers),
    }
    if stats["mean_confidence"] is not None and stats["actual_adopt_rate"] is not None:
        stats["calibration_gap"] = round(
            stats["mean_confidence"] - stats["actual_adopt_rate"], 4
        )
    else:
        stats["calibration_gap"] = None
    return stats


# ── 账本（append-only JSONL） ─────────────────────────────────────────

def _default_data_dir() -> str:
    try:
        from .config import engine_config
        return engine_config().data_dir
    except Exception:  # noqa: BLE001
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _default_ledger_path() -> str:
    return os.path.join(_default_data_dir(), CONTRACT_FILENAME)


def _read_ledger_file(path: str) -> list[dict]:
    """读 JSONL 账本（坏行跳过；文件不存在返回空列表）。"""
    out: list[dict] = []
    if not path or not os.path.exists(path):
        return out
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取编辑契约账本失败: %s", exc)
        return []
    return out


class EditContractLedger:
    """append-only 的编辑契约账本（``data_dir/edit_contracts.jsonl``）。

    所有公共方法 no_raise：账本是观测层，写失败只记日志，绝不影响进化主流程。
    """

    def __init__(self, data_dir: str = "") -> None:
        base = data_dir or _default_data_dir()
        self._path = os.path.join(base, CONTRACT_FILENAME)
        self._records: list[dict] = _read_ledger_file(self._path)

    @property
    def path(self) -> str:
        return self._path

    def _append(self, record: dict) -> bool:
        try:
            parent = os.path.dirname(self._path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("写入编辑契约账本失败: %s", exc)
            return False

    def record(self, entry: dict) -> Optional[dict]:
        """结算一条 archive 条目并 append 到账本；返回契约记录（失败 None）。"""
        try:
            rec = settle_contract(entry)
            # 先落盘再进内存：写失败（磁盘满/权限）时不把没落盘的记录算进 stats，
            # 否则仪表盘与下次重载看到的账本对不上。
            if self._append(rec):
                self._records.append(rec)
            return rec
        except Exception as exc:  # noqa: BLE001
            logger.debug("编辑契约结算异常（忽略）: %s", exc)
            return None

    def records(self) -> list[dict]:
        return list(self._records)

    def stats(self, window: int = DEFAULT_WINDOW) -> dict:
        try:
            return summarize_contracts(self._records, window=window)
        except Exception:  # noqa: BLE001
            return {}


def format_calibration_hint(
    window: int = DEFAULT_WINDOW,
    min_samples: int = MIN_SAMPLES,
    ledger_path: str = "",
) -> str:
    """把校准账本渲染成 evolve prompt 的「自评校准」回灌区块。

    样本不足（n_predicted < min_samples）返回空串——不拿 1~2 条噪声
    去「教育」模型。读取的是账本文件（跨进程最新事实），不是内存缓存。
    """
    try:
        path = ledger_path or _default_ledger_path()
        recs = _read_ledger_file(path)
        if not recs:
            return ""
        st = summarize_contracts(recs, window=window)
        n_pred = int(st.get("n_predicted") or 0)
        if n_pred < max(1, int(min_samples)):
            return ""
        claimed = int(st.get("claimed_adopt") or 0)
        accepted = int(st.get("claimed_accepted") or 0)
        under = int(st.get("underclaimed") or 0)
        prec = st.get("llm_adopt_precision")
        prec_text = f"{prec:.0%}" if isinstance(prec, (int, float)) else "—"
        mc = st.get("mean_confidence")
        ar = st.get("actual_adopt_rate")
        gap = st.get("calibration_gap")
        brier = st.get("brier_mean")
        if isinstance(gap, (int, float)):
            if gap >= _GAP_THRESHOLD:
                conclusion = (
                    "你的自评**明显过于乐观**（自评置信度高出机器实际采纳率"
                    f" {gap:.2f}）——先假设提案会被拒，找出它最可能死在哪个门，"
                    "再决定 should_adopt / confidence。"
                )
            elif gap <= -_GAP_THRESHOLD:
                conclusion = (
                    "你的自评偏保守（机器实际采纳率高于自评置信度"
                    f" {abs(gap):.2f}）——可适当放宽 should_adopt 判定。"
                )
            else:
                conclusion = "自评基本校准（自评置信度与实际采纳率差距在 ±0.25 内）。"
        else:
            conclusion = "置信度字段缺失较多，无法判断校准方向。"
        lines = [
            f"## 自评校准（机器裁决 vs 模型自评，最近 {n_pred} 条有预测的尝试）",
            f"- 自评「可采纳」{claimed} 条 → 机器实际采纳 {accepted} 条"
            f"（命中率 {prec_text}）",
            f"- 自评「不可采纳」{n_pred - claimed} 条 → 机器却采纳 {under} 条",
        ]
        if isinstance(mc, (int, float)) and isinstance(ar, (int, float)):
            brier_text = (
                f"；Brier={brier:.3f}（越接近 0 越准）"
                if isinstance(brier, (int, float)) else ""
            )
            lines.append(
                f"- 平均自评置信度 {mc:.2f} vs 机器实际采纳率 {ar:.2f}"
                f"{brier_text}"
            )
        lines.append(f"- 结论：{conclusion}")
        lines.append("")
        lines.append(
            "**要求**：给出 should_adopt=true 或 confidence>0.7 前，必须逐条对照"
            "上面的硬门规则自检（diff 限幅 / 圈复杂度 / 宣称即承诺 / 拒绝原因不重犯）；"
            "没有把握时 confidence 写 ≤0.4。"
        )
        return "\n".join(lines)
    except Exception as exc:  # noqa: BLE001 - 校准回灌失败绝不影响主提示词
        logger.debug("自评校准提示生成失败: %s", exc)
        return ""