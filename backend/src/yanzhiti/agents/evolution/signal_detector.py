# -*- coding: utf-8 -*-
"""SignalDetector — 伪进化检测（移植自 xingzierai-evoplatform 的 EvoAgent 进化内核）。

原仓库 ``evoagent-sdk/evoagent/evolution/signal_detector.py`` 提供"真进化 vs 伪进化"
的双通道判定。本文件做了两点适配：

1. 去外部依赖（原版依赖 ``..decision_bus.core`` 与 ``..data_flywheel``，本版仅
   保留零依赖的启发式检测，可直接独立使用）。
2. 与 YANZHITI 的 ``AegisLoop.gate()`` 对齐：检测结果以 ``RedTeamResult``
   （verdict=REJECTED + findings）形式返回，直接并入红队门禁的否决链路。

为什么需要它
------------
自进化最大的失败模式是"**伪进化**"——看起来技能在更新，其实只是把同一结论换个
说法、或循环论证、或纯措辞刷新。若不拦截，这类"进化"会污染技能库、挤占有效经验。
SignalDetector 在 AEGIS 门禁链最前端做"廉价预筛"，命中伪进化直接打回，避免浪费
红队/证伪算力。

检测信号（启发式，零依赖可跑；``llm_fn`` 可选增强）：
    - CIRCULAR：循环论证（结论即前提）
    - PHRASING_ONLY：纯措辞刷新（信息量未增）
    - NOVELTY_LOW：新颖度过低（与既有技能高度重叠）
    - FEEDBACK_LOOP：正反馈回环（只强化不改变）
    - NOISE：统计噪声（样本不足/波动无趋势）
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, List, Optional

from ..red_team import RedTeamResult, RedTeamVerdict

logger = logging.getLogger(__name__)


class PseudoEvolutionType(str, Enum):
    """伪进化子类型。"""

    CIRCULAR = "circular"            # 循环论证
    PHRASING_ONLY = "phrasing_only"  # 纯措辞刷新
    NOVELTY_LOW = "novelty_low"      # 新颖度过低
    FEEDBACK_LOOP = "feedback_loop"  # 正反馈回环
    NOISE = "noise"                  # 统计噪声
    NONE = "none"                    # 非伪进化（真进化）


@dataclass
class PseudoEvolutionSignal:
    """一条伪进化信号。"""

    ptype: PseudoEvolutionType
    score: float            # [0,1]，越高越确信是伪进化
    reason: str = ""
    evidence: List[str] = field(default_factory=list)


@dataclass
class CompositeSignal:
    """AEGIS 运行指标聚合（对应原仓库上报字段，供前端/监控消费）。

    多数字段为可选；仅 ``signal_type``/``context`` 必填。用于把"伪进化检测"结果
    与"进化成功率"等运行指标一起上报，便于观察闭环健康度。
    """

    signal_type: str
    context: dict = field(default_factory=dict)
    importance: float = 0.5
    confidence: float = 0.5
    source: str = "aegis"
    timestamp: Optional[float] = None
    metadata: dict = field(default_factory=dict)


_PHRASING_ONLY_PATTERNS = [
    r"^(优化|改进|提升|增强|完善)\s*(了)?\s*(该|此|这个|上述|当前|现有)",
    r"\b(简而言之|换句话说|即|也就是)\b",
    r"^(我们|系统)\s*(应该|需要|必须|建议)\s*(更加|更)",
]

# 循环论证：结论包含"因为是 X，所以 X"式同义反复
_CIRCULAR_PATTERNS = [
    r"(.+?)\s*(是)?\s*(因为|由于|因为该|源自)\s*\1\s*(因此|所以|故|于是)",
    r"\b(.{2,})\b\s*(意味着|说明|表明|即是|就是)\s*\b\1\b",
    r"(.+?)\s*=\s*\1\s*$",
    # 中文连写循环：捕捉"X ... X"式重复子串（X 长度 >= 3 中文字）
    r"([\u4e00-\u9fff]{3,}).{0,12}?\1",
]

# 新颖度过低：高频空话词占比过高
_FLUFF_WORDS = [
    "高效", "智能", "自动化", "鲁棒", "灵活", "可扩展", "最佳实践", "业界领先",
    "无缝", "端到端", "一站式", "赋能", "闭环", "沉淀", "复用", "持续",
]
_FLUFF_THRESHOLD = 0.35  # 空话词占全部实词比超此值 → 疑似纯措辞刷新

_MIN_CONTENT_CHARS = int(__import__("os").environ.get("YANZHITI_SIGDET_MIN_CHARS", "40"))


class SignalDetector:
    """伪进化检测器。

    Args:
        llm_fn: 可选 LLM 函数 ``str -> str``/``async``，用于增强判定；
            未提供时走启发式回退（零依赖）。
        llm_weight: LLM 判定在融合时的权重 [0,1]，默认 0.4。
    """

    def __init__(
        self,
        llm_fn: Optional[Callable[[str], str]] = None,
        llm_weight: float = 0.4,
    ):
        self.llm_fn = llm_fn
        self.llm_weight = max(0.0, min(1.0, llm_weight))

    # ── 主入口 ──
    def detect_pseudo_evolution(
        self,
        candidate: str,
        existing: Optional[str] = None,
        metrics: Optional[dict] = None,
    ) -> PseudoEvolutionSignal:
        """判定 candidate 是否为伪进化。

        Args:
            candidate: 候选进化内容（技能更新/经验包正文）。
            existing: 既有技能正文，用于新颖度对比（None 则跳过重叠检测）。
            metrics: 可选运行指标（如 success_rate 时序），用于噪声/回环检测。
        """
        candidate = (candidate or "").strip()
        signals: List[PseudoEvolutionSignal] = []

        # 0) 内容过短：信息量不足，视为噪声
        if len(candidate) < _MIN_CONTENT_CHARS:
            signals.append(
                PseudoEvolutionSignal(
                    PseudoEvolutionType.NOISE, 0.7,
                    reason=f"内容过短（{len(candidate)}<{_MIN_CONTENT_CHARS} 字符），信息量不足",
                )
            )

        # 1) 循环论证
        if self._matches_any(_CIRCULAR_PATTERNS, candidate):
            signals.append(
                PseudoEvolutionSignal(
                    PseudoEvolutionType.CIRCULAR, 0.8,
                    reason="检测到循环论证：结论与前提同义反复",
                )
            )

        # 2) 纯措辞刷新（空话密度过高）
        fluff = self._fluff_ratio(candidate)
        if fluff >= _FLUFF_THRESHOLD:
            signals.append(
                PseudoEvolutionSignal(
                    PseudoEvolutionType.PHRASING_ONLY, min(0.95, 0.5 + fluff),
                    reason=f"空话密度 {fluff:.0%} 过高，疑似纯措辞刷新",
                    evidence=[w for w in _FLUFF_WORDS if w in candidate][:5],
                )
            )

        # 3) 新颖度过低（与既有高度重叠）
        if existing:
            overlap = self._overlap_ratio(candidate, existing)
            if overlap >= 0.7:
                signals.append(
                    PseudoEvolutionSignal(
                        PseudoEvolutionType.NOVELTY_LOW, min(0.9, 0.4 + overlap * 0.5),
                        reason=f"与既有技能重叠度 {overlap:.0%}，新颖度过低",
                    )
                )

        # 4) 统计噪声 / 正反馈回环（基于 metrics）
        if metrics:
            sig = self._detect_metric_anomaly(metrics)
            if sig:
                signals.append(sig)

        # 5) 可选 LLM 增强
        if self.llm_fn:
            llm_sig = self._llm_check(candidate, existing)
            if llm_sig:
                signals.append(llm_sig)

        if not signals:
            return PseudoEvolutionSignal(PseudoEvolutionType.NONE, 0.0, "未检出伪进化信号")

        # 取最强信号作为主判定
        strongest = max(signals, key=lambda s: s.score)
        return strongest

    # ── 便捷：直接产出 AEGIS 门禁否决 ──
    def gate(self, candidate: str, existing: Optional[str] = None,
             metrics: Optional[dict] = None) -> RedTeamResult:
        """对候选做伪进化预筛，命中即用 RedTeamResult(REJECTED) 形式返回。

        可直接并入 ``AegisLoop.gate()`` 的否决链路：

            res = detector.gate(content, existing_skill)
            if res.verdict == RedTeamVerdict.REJECTED:
                return res
        """
        sig = self.detect_pseudo_evolution(candidate, existing, metrics)
        if sig.ptype == PseudoEvolutionType.NONE:
            return RedTeamResult(verdict=RedTeamVerdict.PASSED, score=0.0)
        return RedTeamResult(
            verdict=RedTeamVerdict.REJECTED,
            score=sig.score,
            findings=[f"[伪进化:{sig.ptype.value}] {sig.reason}"] + sig.evidence,
            suggestions=["补充可检验的具体改进点，避免同义反复或空泛措辞"],
        )

    # ── 内部启发式 ──
    @staticmethod
    def _matches_any(patterns: List[str], text: str) -> bool:
        return any(re.search(p, text) for p in patterns)

    @staticmethod
    def _fluff_ratio(text: str) -> float:
        """空话密度：空话词命中数 / 估算语义词数。

        中文无空格分词，故直接扫描空话词命中，并用「非空话的 2 字以上中文片段」
        作为语义词近似分母（避免整句被当作单一 token）。
        """
        if not text.strip():
            return 0.0
        fluff_hits = sum(text.count(w) for w in _FLUFF_WORDS)
        if fluff_hits == 0:
            return 0.0
        # 估算语义词数：去掉空话词后剩余的中文/英文词片段数（近似）。
        residual = text
        for w in _FLUFF_WORDS:
            residual = residual.replace(w, " ")
        semantic_tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z]{2,}", residual)
        total_approx = fluff_hits + len(semantic_tokens)
        if total_approx == 0:
            return 0.0
        return min(1.0, fluff_hits / total_approx)

    @staticmethod
    def _overlap_ratio(a: str, b: str) -> float:
        """与既有技能的词重叠度（中英文混合，按子串窗口近似）。

        中文无空格，用 2 字滑动窗口集合近似「词集合」做 Jaccard。
        """
        def windows(s: str, k: int = 2) -> set:
            han = "".join(re.findall(r"[\u4e00-\u9fff]", s))
            lat = re.findall(r"[a-zA-Z]{2,}", s)
            out = set()
            for i in range(len(han) - k + 1):
                out.add(han[i:i + k])
            out.update(lat)
            return out
        sa, sb = windows(a), windows(b)
        if not sa or not sb:
            return 0.0
        return len(sa & sb) / len(sa | sb)

    @staticmethod
    def _detect_metric_anomaly(metrics: dict) -> Optional[PseudoEvolutionSignal]:
        series = metrics.get("success_rate")
        if isinstance(series, (list, tuple)) and len(series) >= 3:
            recent = series[-3:]
            if max(recent) - min(recent) < 0.02 and series[-1] <= series[0]:
                return PseudoEvolutionSignal(
                    PseudoEvolutionType.NOISE, 0.6,
                    reason="成功率无明显趋势波动，疑似统计噪声",
                )
            # 单调只升不降且无外部变化 → 正反馈回环嫌疑
            if all(recent[i] <= recent[i + 1] for i in range(len(recent) - 1)) \
                    and metrics.get("external_change_count", 0) == 0:
                return PseudoEvolutionSignal(
                    PseudoEvolutionType.FEEDBACK_LOOP, 0.55,
                    reason="成功率单调上行但无外部改动，疑似正反馈回环自强化",
                )
        return None

    def _llm_check(
        self, candidate: str, existing: Optional[str]
    ) -> Optional[PseudoEvolutionSignal]:
        try:
            prompt = (
                "判断以下技能更新是否属于'伪进化'（循环论证/纯措辞刷新/无新信息）：\n"
                f"{candidate[:1000]}\n既有技能：\n{(existing or '')[:500]}\n"
                "若属伪进化，输出 JSON {type, score, reason}；否则输出 {type:'none'}。"
            )
            resp = self.llm_fn(prompt)
            start, end = resp.find("{"), resp.rfind("}") + 1
            if start < 0 or end <= start:
                return None
            import json
            data = json.loads(resp[start:end])
            ptype = PseudoEvolutionType(data.get("type", "none"))
            if ptype == PseudoEvolutionType.NONE:
                return None
            return PseudoEvolutionSignal(
                ptype, float(data.get("score", 0.5)),
                reason=data.get("reason", "LLM 判定为伪进化"),
            )
        except Exception as e:  # noqa: BLE001
            logger.debug("signal_detector: LLM 增强失败，忽略: %s", e)
            return None


__all__ = [
    "PseudoEvolutionType",
    "PseudoEvolutionSignal",
    "CompositeSignal",
    "SignalDetector",
]
