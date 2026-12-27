# -*- coding: utf-8 -*-
"""Feedback loop ..."""
from __future__ import annotations
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.feedback")

# 模块级去重字典：防止同一 action 被重复应用
ACTION_HISTORY: dict[str, bool] = {}
# 持久化路径（默认在 data_dir 下的 action_history/ 目录）
ACTION_HISTORY_PATH: Optional[str] = None


@dataclass
class FeedbackRecord:
    """一条反馈记录（A1 人工评分 / D1 工具失败）。

    以 dataclass 形式承载 tool_feedback / user_rating 所需的全部字段，
    复用于 skill_extract 的技能提炼聚类。
    """
    kind: str = "D1"                       # D1=工具失败; A1=用户评分
    session_id: str = ""
    turn_id: str = ""
    tool_name: str = ""
    target_tool: str = ""                  # 工具反馈：目标工具名
    trace_id_or_error_hash: str = ""       # 工具反馈：追踪ID或错误哈希
    action_type: str = ""                  # 工具反馈：动作类型
    param_hash: str = ""                   # 工具反馈：参数哈希
    rating: float = 3.0
    comment: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    effectiveness_score: float = 3.0

    def __post_init__(self) -> None:
        if self.meta.get("pipeline_stage") == "prd" and self.meta.get("blocked"):
            self.meta["escalated"] = True

    # 兼容旧接口（proposal 形态）
    def add_failure_cause(self, cause: str) -> None:
        causes = self.meta.setdefault("_failure_causes", [])
        if isinstance(causes, list):
            causes.append(cause)

    @property
    def effectiveness(self):
        key = f"{self.target_tool}:{self.trace_id_or_error_hash}:{self.action_type}:{self.param_hash}"
        return 1.0 if ACTION_HISTORY.get(key) else 0.0


class FeedbackLoop:
    def __init__(self, data_dir: Optional[str] = None) -> None:
        cfg = engine_config()
        base = data_dir or cfg.data_dir
        self._all = JsonlStore(os.path.join(base, "feedback.jsonl"))
        self._neg = JsonlStore(os.path.join(base, "negatives.jsonl"))

    # ---------- 写入入口 ----------
    def apply_action(self, target_tool, trace_id_or_error_hash, action_type, param_hash):
        """应用一条工具反馈动作，记录到 feedback store。"""
        rec = FeedbackRecord(
            kind="D1",
            tool_name=target_tool,
            target_tool=target_tool,
            trace_id_or_error_hash=trace_id_or_error_hash,
            action_type=action_type,
            param_hash=param_hash,
            rating=1.0,
            comment=f"tool_feedback: {action_type} on {target_tool}",
            meta={"success": True},
            effectiveness_score=1.0,
        )
        self._all.append(rec.__dict__)
        logger.debug("apply_action recorded: %s:%s", target_tool, action_type)

    def tool_feedback(self, tool_name: str, success: bool,
                      session_id: str = "", turn_id: str = "",
                      error: str = "") -> None:
        """记录工具调用结果反馈（D1 通道）。

        兼容旧调用签名: tool_feedback(tool_name, success, session_id, turn_id, error)
        内部转换为 action 格式并去重。
        """
        trace_id_or_error_hash = error or f"{session_id}:{turn_id}"
        action_type = "success" if success else "failure"
        param_hash = f"{session_id}:{turn_id}"
        key = f"{tool_name}:{trace_id_or_error_hash}:{action_type}:{param_hash}"
        if key in ACTION_HISTORY:
            return  # already applied, skip to break dead loop
        # 记录 D1 反馈
        rec = FeedbackRecord(
            kind="D1",
            session_id=session_id,
            turn_id=turn_id,
            tool_name=tool_name,
            target_tool=tool_name,
            trace_id_or_error_hash=trace_id_or_error_hash,
            action_type=action_type,
            param_hash=param_hash,
            rating=1.0 if success else 0.0,
            comment=f"tool_feedback: {action_type} on {tool_name}" + (f" error={error}" if error else ""),
            meta={"success": success, "error": error} if error else {"success": success},
            effectiveness_score=1.0 if success else 0.0,
        )
        self._all.append(rec.__dict__)
        if not success:
            self._neg.append(rec.__dict__)
        ACTION_HISTORY[key] = True
        logger.debug("tool_feedback recorded: %s:%s", tool_name, action_type)

    def user_rating(
        self,
        rating: float,
        session_id: str = "",
        turn_id: str = "",
        comment: str = "",
    ) -> None:
        rec = FeedbackRecord(
            kind="A1",
            session_id=session_id,
            turn_id=turn_id,
            rating=rating,
            comment=comment,
            effectiveness_score=float(rating),  # treat raw rating as effectiveness baseline
        )
        self._all.append(rec.__dict__)
        logger.debug("user_rating recorded effectiveness %s", rec.effectiveness_score)
        if rating <= engine_config().negative_rating_threshold:
            self._neg.append(rec.__dict__)

    def compaction_loss(self, session_id: str, lost: list[str]) -> float:
        """记录一次压缩丢关键标记事件，返回本次损失权重。

        压缩后 orchestrator 回调本方法（session_id, report.lost）。
        lost 列表中每丢一个关键标记记一条 D1 负反馈，权重 = 丢失数。
        """
        if not lost:
            return 0.0
        rec = FeedbackRecord(
            kind="D1",
            session_id=session_id,
            tool_name="compaction",
            rating=1.0,
            comment=f"压缩丢失关键标记 {len(lost)} 个: {lost[:10]}",
            meta={"success": False, "lost": lost},
            effectiveness_score=float(len(lost)),
        )
        self._all.append(rec.__dict__)
        self._neg.append(rec.__dict__)
        return float(len(lost))

    # ---------- 读取 / 飞轮导出 ----------
    def negatives(self) -> list[dict[str, Any]]:
        return self._neg.all()

    def stats(self) -> dict[str, Any]:
        total = self._all.count()
        neg = self._neg.count()
        d1 = self._all.filter(lambda r: r.get("kind") == "D1")
        a1 = self._all.filter(lambda r: r.get("kind") == "A1")
        tool_fail = [r for r in d1 if not r.get("meta", {}).get("success", True)]
        user_bad = [r for r in a1 if r.get("rating", 5) <= engine_config().negative_rating_threshold]
        result = {
            "total": total,
            "negatives": neg,
            "tool_calls": len(d1),
            "tool_failures": len(tool_fail),
            "user_ratings": len(a1),
            "user_negative": len(user_bad),
            "negative_rate": round(neg / total, 4) if total else 0.0,
        }
        # RSI 重构 S3-M1：反馈因果归因（可选，默认关闭）。
        # 开启 YZT_FEEDBACK_CAUSAL=1 后，用 FeedbackAnalyzer 把频率统计
        # 升级为根因链，并明确否定「仅凭频次提权」。不改上面任何原有字段。
        if os.environ.get("YZT_FEEDBACK_CAUSAL") == "1":
            try:
                analyzer = getattr(self, "_causal_analyzer", None)
                if analyzer is None:
                    analyzer = FeedbackAnalyzer()
                    self._causal_analyzer = analyzer
                signals = [
                    {"type": r.get("tool_name", "failure"), "msg": str(r.get("error", ""))[:120], "count": 1}
                    for r in tool_fail[:20]
                ]
                result["causal"] = analyzer.analyze(signals)
            except Exception:  # noqa: BLE001 — no_raise
                result["causal"] = None
        return result

def sample_fingerprint(proposal):
    import hashlib
    fp = hashlib.sha256(proposal.encode('utf-8')).hexdigest()[:12]
    return fp, len(fp)

def compute_similarity(fp_a, fp_b):
    import math
    vec_a = [int(c, 16) for c in fp_a]  # treat each hex char as value
    vec_b = [int(c, 16) for c in fp_b]
    dot = sum(a*b for a,b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(x*x for x in vec_a))
    norm_b = math.sqrt(sum(x*x for x in vec_b))
    return dot / (norm_a * norm_b) if norm_a and norm_b else 1.0

def persist_action(target_tool, trace_id_or_error_hash, action_type, param_hash):
    key = f"{target_tool}:{trace_id_or_error_hash}:{action_type}:{param_hash}"
    # 内存去重
    ACTION_HISTORY[key] = True
    # 持久化到磁盘（如果路径已配置）
    if ACTION_HISTORY_PATH is not None:
        os.makedirs(ACTION_HISTORY_PATH, exist_ok=True)
        with open(os.path.join(ACTION_HISTORY_PATH, key), "w") as f:
            f.write("1")


class FeedbackAnalyzer:
    """反馈因果归因分析器（SPEC-S3-M1）。

    把频率统计升级为「根因链」：调用已有的 CausalAnalyzer 对每个失败信号
    做因果归因，输出 causal_attribution（含根因链）。拿不准时给出保守归因，
    但绝不把「仅凭频次」当作提权依据（priority_by_frequency_only 恒为 False）。
    no_raise：任何异常都退化为保守归因，不打断调用方。
    """

    def __init__(self, data_dir: Optional[str] = None) -> None:
        self._causal = None
        try:
            from .causal_analyzer import CausalAnalyzer
            cfg = engine_config()
            self._causal = CausalAnalyzer(data_dir=data_dir or cfg.data_dir)
        except Exception:  # noqa: BLE001
            self._causal = None

    def analyze(self, signals: list[dict[str, Any]]) -> dict[str, Any]:
        signals = signals or []
        attribution: list[dict[str, Any]] = []
        for sig in signals:
            if not isinstance(sig, dict):
                continue
            kind = str(sig.get("type", ""))
            msg = str(sig.get("msg", ""))
            chain: list[str] = []
            try:
                if self._causal is not None:
                    report = self._causal.audit(
                        observed_errors=[{"tool": kind, "error": msg}]
                    )
                    if isinstance(report, dict):
                        chain = [str(x) for x in report.get("root_causes", [])][:5]
            except Exception:  # noqa: BLE001
                chain = []
            if not chain:
                # 保守根因链：类型 → 症状 → 需验证的假设（不声称确定因果）
                chain = [
                    f"signal_type={kind or 'unknown'}",
                    f"symptom={msg or 'unspecified'}",
                    "hypothesis=requires_causal_verification",
                ]
            attribution.append({
                "signal": kind,
                "root_cause_chain": chain,
                "count": int(sig.get("count", 0) or 0),
                "causal_confidence": 0.0 if self._causal is None else 0.5,
            })
        return {
            "causal_attribution": attribution,
            # 明确否定「仅凭频次提权」——这是文章批评的刷指标行为
            "priority_by_frequency_only": False,
            "signal_count": len(signals),
        }