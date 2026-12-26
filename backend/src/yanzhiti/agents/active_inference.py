# -*- coding: utf-8 -*-
"""主动推断 / 预测编码（Active Inference / Predictive Coding）—— 蓝图 P2-H。

理论来源（2024-2025 前沿）：
  * Predictive Coding（Friston 的自由能原理 / 主动推断）：大脑持续用"生成
    模型"预测感官输入，真实输入与预测的**预测误差**驱动两类行为——
    更新内部模型（感知），或行动以改变输入使误差最小化（主动推断）。
  * AI 对齐应用：让 agent 显式维护"用户意图先验"，对最可能的后续需求做
    **预测驱动的预取**（预取工具 / 经验 / 候选澄清），从而
      - 减少"答非所问"造成的往返（预测误差大时主动澄清）；
      - 在误差小时提前准备（预取工具调用或相关证据），加速响应。

本模块实现轻量版：
  * ``IntentPrior`` 维护近期查询的滑动窗口 + 由 task_router 给出的任务指纹，
    形成对用户"当前意图簇"的先验估计（概率分布）。
  * ``predict()`` 用先验 + 当前查询计算"预测误差"：若当前查询与先验高度一致
    则误差小（可预取）；若偏离大则误差大（需先澄清/更新先验）。
  * ``prefetch()`` 在误差小时返回预测到的"下一步最可能需求"提示
    （工具预取 / 经验预取 / 候选澄清问题），供 _reply 注入为轻量提示。

零依赖、默认关闭（``YANZHITI_ACTIVE_INFERENCE_ENABLED=1``）。
"""

from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter, deque
from dataclasses import dataclass, field
from typing import Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)


def enabled() -> bool:
    return EnvVarLoader.get_bool("YANZHITI_ACTIVE_INFERENCE_ENABLED", False)


_WINDOW = EnvVarLoader.get_int("YANZHITI_ACTIVE_INFERENCE_WINDOW", 5, min_value=1, max_value=20)
# 预测误差阈值：误差 <= 该值视为"符合先验"，可预取；否则需澄清。
_CONFIRM_THRESHOLD = EnvVarLoader.get_float("YANZHITI_ACTIVE_INFERENCE_CONFIRM", 0.35,
                                            min_value=0.0, max_value=1.0)

#: 无法归类时必须问的问题。措辞保持通用 —— 此时我们连领域都不知道，
#: 任何具体问题（"你要什么语言？"）都会误导。
_UNCLASSIFIABLE_CLARIFY = (
    "没能识别出这段请求属于哪类任务。请补充一句话说明你想做什么"
    "（例如：改代码 / 做分析 / 查资料 / 写东西 / 排计划）？"
)

#: 真实反馈通道的窗口倍率：保留 window × 该倍率 条结果记录。
_OUTCOME_WINDOW_FACTOR = 4

#: N2 抗劫持自强化：outcome 权重的新近度衰减因子。
#: 每条已落地结果按 ``decay ** age`` 加权（``age=0`` 是本轮，向后递增）。
#:
#: 取值依据（实测，见 ``_n2_baseline.py``）：FIFO 平权平均在 5 轮劫持后
#: 需 maxlen(20) 轮才把痕迹冲干净，第 8 轮仍停在 0.385。要让它像"最近
#: 的窗口"而不是"最近 20 轮"，半衰期应落在 window(5) 附近：
#:     decay ** 5 = 0.5  →  decay ≈ 0.87
#: 取 0.85（半衰期 ≈ 4.3 轮）比 0.87 略激进：劫持痕迹衰减快于窗口本身，
#: 保证旧证据在窗口翻篇前就已失去话语权。下限 0.5 防"只信最新一轮"导致
#: 单点噪声主导（那会把一次误判直接变成全盘改写，正是要避免的另一种极端）。
_OUTCOME_DECAY = EnvVarLoader.get_float(
    "YANZHITI_ACTIVE_INFERENCE_OUTCOME_DECAY", 0.85, min_value=0.5, max_value=1.0
)


# ── N3 静默失败可观测性 ────────────────────────────────────────────────
#: 被 ``try/except: pass`` 吞掉的异常的环形缓冲区容量。
_SILENT_FAILURE_LIMIT = EnvVarLoader.get_int(
    "YANZHITI_ACTIVE_INFERENCE_SILENT_LIMIT", 10, min_value=1, max_value=200
)

#: 进程内环形缓冲区：最近 ``_SILENT_FAILURE_LIMIT`` 次被静默吞掉的异常。
#:
#: 为什么需要它：``save_user_model`` / ``load_user_model`` 里的
#: ``except Exception: return False`` 是**故意的**——长期用户模型的持久化
#: 失败不该打断一轮对话。但"故意吞掉"和"静默失败不可见"是两回事：调用方
#: 只拿到 ``False``，无法区分「存储被禁用」（正常）与「写入真崩了」（缺陷）。
#: 这正是本项目反复踩的「门禁假绿」在运行时的同构版本。
#:
#: 用 deque 而非 logging：日志会被 level 配置降级、被重定向、在测试里丢失；
#: 而这里要求**可被程序化查询**（``get_silent_failures()``），测试才能断言。
_SILENT_FAILURES: deque[dict] = deque(maxlen=_SILENT_FAILURE_LIMIT)


def _record_silent_failure(where: str, exc: BaseException) -> None:
    """把一次被吞掉的异常记进环形缓冲区（N3）。

    ``where`` 用 ``模块.函数`` 形式，便于定位；``error`` 存异常类名 + 消息，
    不存整个 traceback 对象（避免长驻引用把帧链钉在内存里——追查内存时那种
    悬挂引用比没有记录更难查）。
    """
    _SILENT_FAILURES.append({
        "where": where,
        "error": f"{type(exc).__name__}: {exc}",
        "at": time.time(),
    })


def get_silent_failures() -> list[dict]:
    """返回静默失败记录的副本（oldest first），供调用方/测试检查（N3）。"""
    return list(_SILENT_FAILURES)


def clear_silent_failures() -> None:
    """清空静默失败缓冲区（测试用；避免用例间串味）。"""
    _SILENT_FAILURES.clear()

#: 歧义关键词：这些词是常见的中文技术用语，单独出现时**不指示意图**。
#: 只有在没有任何「强关键词」命中时，它们才作为兜底证据生效。
#:
#: **入选标准**（新增弱词时必须满足）：
#:   1. 该词在**别的领域**的句子里也会自然出现（如「有没有类似的实现」）；
#:   2. 该词**单独出现**时无法唯一确定意图，需与其它强词联合判定；
#:   3. 把它降级为弱词后，原本由它**独占**判定的句子不会变成无法归类
#:      （反例：``"实现这个功能"`` —— 故不能删除，只能降级）。
#: 例行审查：每季度复查一次，看是否有词因上下文判别力提升而可**升回**强词，
#: 或发现新的跨域冲突需要**降级**。
#:
#: 背景（基线 §3.1）：``"查一下有没有类似的实现"`` 同时命中 coding 的
#: ``实现`` 与 search 的 ``查``，各 1 分打平，而旧的「命中数最多者胜」规则
#: 在平手时按字典声明顺序裁决 —— coding 声明在前，于是赢下所有平局。
#:
#: **重要更正**：曾以为 ``实现`` 是唯一跨域泄漏的 coding 词，实测证伪 ——
#: ``函数``/``脚本``/``重构`` 等在跨域句子里同样造成平局（见
#: ``TestTieBreakIsStructuralNotWordSpecific``）。所以**弱词表不是这类缺陷的
#: 通用解法，它只是把最明显的一例从源头掐掉**；真正通用的机制是
#: ``_cluster_of`` 的**上下文裁决层**（平局时依窗口支持度判定）。
#: 新增跨域冲突时，优先考虑上下文缺陷而非继续扩建本表。
_WEAK_KEYWORDS: frozenset[str] = frozenset({"实现"})

# 意图簇关键词 → 预取策略
_INTENT_CLUSTERS: dict[str, dict] = {
    "coding": {
        "keywords": ["代码", "函数", "实现", "bug", "调试", "重构", "脚本", "编译",
                     "报错", "code", "debug", "refactor"],
        "prefetch_tool": "read_file / execute 工具",  # 下一步很可能要读/跑代码
        "clarify": "目标语言/运行环境/复现步骤？",
    },
    "analysis": {
        "keywords": ["分析", "比较", "评估", "论证", "推导", "why", "analyze", "prove"],
        "prefetch_tool": "检索工具（引证数据）",
        "clarify": "分析范围与评判标准？",
    },
    "search": {
        "keywords": ["搜索", "查", "找", "资料", "网页", "search", "find", "检索"],
        "prefetch_tool": "web_search / 浏览器工具",
        "clarify": "信息时效与来源偏好？",
    },
    "writing": {
        "keywords": ["写", "文章", "报告", "总结", "文案", "邮件", "draft", "summary"],
        "prefetch_tool": "无特定工具（直接生成）",
        "clarify": "读者对象与篇幅要求？",
    },
    "planning": {
        "keywords": ["规划", "计划", "方案", "步骤", "roadmap", "plan", "step"],
        "prefetch_tool": "无特定工具（先出步骤）",
        "clarify": "约束条件与交付时间？",
    },
}


@dataclass
class InferenceResult:
    """一次主动推断决策。"""

    predicted_cluster: Optional[str]      # 预测到的意图簇
    prediction_error: float               # 0..1，越大越偏离先验
    confirm: bool                         # 误差 <= 阈值 → 可预取
    prefetch_hint: str = ""               # 预取提示（误差小时）
    clarify_hint: str = ""                # 澄清提示（误差大时）
    prior_top: list[tuple[str, float]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "predicted_cluster": self.predicted_cluster,
            "prediction_error": round(self.prediction_error, 3),
            "confirm": self.confirm,
            "prefetch_hint": self.prefetch_hint,
            "clarify_hint": self.clarify_hint,
            "prior_top": [(c, round(p, 3)) for c, p in self.prior_top],
        }

    def to_hypothesis(self) -> str:
        """固化为黑板 HYPOTHESIS 槽文本（跨轮预测联动）。

        把"预测的意图簇 + 预测误差 + 下一步预期"凝结成一句可回写黑板的假设，
        供后续轮次在黑板汇聚态中读到，实现跨轮主动推断。
        """
        if not self.predicted_cluster:
            return ""
        if self.confirm:
            nxt = self.prefetch_hint or "保持当前意图簇"
            return (f"假设用户意图={self.predicted_cluster} "
                    f"(预测误差={self.prediction_error:.2f}，符合先验)；"
                    f"预期下一步：{nxt}")
        return (f"假设用户意图偏移至={self.predicted_cluster} "
                f"(预测误差={self.prediction_error:.2f}，偏离先验)；"
                f"待确认：{self.clarify_hint}")


class IntentPrior:
    """维护用户意图先验（轻量滑动窗口 + 概率估计）。"""

    def __init__(self, window: int = _WINDOW, outcome_decay: Optional[float] = None):
        self._window = window
        self._history: deque[str] = deque(maxlen=window)
        self._fingerprint: Optional[str] = None  # 由 task_router 注入的任务指纹
        #: 真实反馈通道：每条为 1.0（上一轮预测被纠正）或 0.0（被接受）。
        #: 这是 prediction_error 里唯一"来自世界"的部分 —— 其余都只是
        #: 当下的几何量。见 ``record_outcome`` / ``outcome_error``。
        self._outcomes: deque[float] = deque(
            maxlen=max(4, window * _OUTCOME_WINDOW_FACTOR)
        )
        #: N2 新近度衰减因子；``1.0`` 等价于旧 FIFO 平权行为（用于基线对照）。
        clamp = 0.5 if outcome_decay is None else max(0.5, min(1.0, outcome_decay))
        self._decay = float(_OUTCOME_DECAY if outcome_decay is None else clamp)

    def observe(self, query: str, fingerprint: Optional[str] = None) -> None:
        if query and query.strip():
            self._history.append(query.strip().lower())
        if fingerprint:
            self._fingerprint = fingerprint

    # ── 真实反馈通道（中脑精度的唯一实测来源） ──
    def record_outcome(self, corrected: bool) -> None:
        """Fold one turn's real outcome into the error signal (P1-A bridge).

        Call this after the turn resolves, with what *actually* happened:
        ``corrected=True`` when the user corrected / interrupted / re-asked
        (i.e. ``ErrorLedger`` classified the turn as an error), ``False``
        when it landed.

        This is what turns ``prediction_error`` from a pure geometric
        quantity into a measured one. The geometric part answers "did this
        query look like the recent ones?"; it cannot answer "was I right?",
        because looking consistent and being correct are different claims.
        Only the world can answer the second, and this is the door it comes
        through — the same ``ErrorLedger`` signal the A-line already
        computes, so no new instrumentation is required.
        """
        self._outcomes.append(1.0 if corrected else 0.0)

    def outcome_error(self) -> Optional[float]:
        """Rolling *measured* error, or ``None`` when nothing has landed yet.

        Returns ``None`` rather than 0.0 for an empty channel: a system that
        has never been evaluated must not report a perfect record.

        N2 抗劫持自强化：这是**加权**平均，不是平权平均。每条结果按
        ``_OUTCOME_DECAY ** age`` 加权（``age=0`` 为最近一轮）。原因实测
        （``_n2_baseline.py``）：平权平均下 5 轮劫持的痕迹要 20 轮才冲净，
        第 8 轮仍停在 0.385——那描述的是"最近 20 轮"而非"最近 window 轮"。

        权重不归一化到 1 以外的语义：这里除以权重和，所以返回值仍是
        ``[0, 1]`` 区间内的比例，与旧实现同量纲、可平滑替换。
        """
        if not self._outcomes:
            return None
        # 旧的在前、新的在后 → 反转后 age=0 是最近一轮。
        weighted = 0.0
        total = 0.0
        for age, value in enumerate(reversed(self._outcomes)):
            w = self._decay ** age
            weighted += value * w
            total += w
        if total <= 0.0:  # 理论上不可达（decay 有下限 0.5）；防御而非假设
            return sum(self._outcomes) / len(self._outcomes)
        return weighted / total

    def outcome_series(self) -> list[float]:
        """Raw measured-error series (oldest first), for variance estimation.

        This is the series a precision estimator needs. Unlike the
        per-query geometric share (which is a *design* quantity and takes
        at most a handful of distinct values), this series moves with real
        user behaviour and is what ``1/var`` was always intended to be
        taken over.
        """
        return list(self._outcomes)

    def _cluster_of(self, text: str, context: Optional[Counter] = None) -> Optional[str]:
        """Best intent cluster for ``text``, with ambiguity handling.

        The original rule was "most keyword hits wins", with ties silently
        resolved by *dict declaration order* — ``coding`` is declared first,
        so it won every tie. Baseline §3.1 caught the consequence:
        ``"查一下有没有类似的实现"`` in a search conversation scored one hit
        for each (``实现`` vs ``查``) and was classified ``coding``.

        Two layers now, addressing two distinct defects:

        1. **Weak keywords do not discriminate.** Terms in
           :data:`_WEAK_KEYWORDS` are common technical Chinese that indicate
           *what is being talked about*, not *what is being asked for*.
           They are scored separately and consulted only when no strong
           keyword fired, so a borrowed word can no longer outvote a real
           intent verb — while still classifying a query like
           ``"实现这个功能"`` where it is the only evidence.
        2. **Ties defer to context.** Among clusters that are still level,
           prefer the one the recent window actually supports.

        **These two are not redundant layers, and the second is not a
        fallback.** Measured behaviour (see
        ``TestTieBreakIsStructuralNotWordSpecific``): the weak tier only
        removes the one tie caused by ``实现``; ties caused by ``函数`` /
        ``脚本`` / ``重构`` in cross-domain sentences *remain* and are
        still won by ``coding`` on declaration order when no context is
        supplied. Supplying a clean context rescues 3 of 3 measured ties
        (search / analysis / planning). So the context rule is the
        **generalising** mechanism and the weak tier is the narrow patch
        for the single most visible case.

        One honest caveat, measured rather than assumed: context is read
        from the same window it is used to classify, so a *persistently*
        poisoned window can still side with the poison. That failure mode
        is real, though not reachable for the hijack case above (the weak
        tier removes ``coding`` from contention entirely, so no tie
        forms). It is the reason the weak tier exists at all rather than
        the fix resting on context alone.

        ``context`` is passed in rather than read from ``self._history`` so
        callers that already computed a prior (e.g. :meth:`predict`) do not
        pay for a second scan, and so the function stays pure and testable.
        """
        strong: dict[str, int] = {}
        weak: dict[str, int] = {}
        for name, spec in _INTENT_CLUSTERS.items():
            hits = [kw for kw in spec["keywords"] if kw.lower() in text]
            if not hits:
                continue
            n_strong = sum(1 for kw in hits if kw not in _WEAK_KEYWORDS)
            if n_strong:
                strong[name] = n_strong
            if len(hits) > n_strong:
                weak[name] = len(hits) - n_strong

        scores = strong or weak
        if not scores:
            return None

        best_hits = max(scores.values())
        tied = [n for n, h in scores.items() if h == best_hits]
        if len(tied) == 1:
            return tied[0]

        # Tie: prefer a cluster the recent window supports. ``> 0`` keeps
        # this a real preference rather than a coin flip on equal support.
        if context:
            supported = [(context.get(n, 0.0), n) for n in tied]
            best_support = max(s for s, _ in supported)
            if best_support > 0:
                preferred = [n for s, n in supported if s == best_support]
                if len(preferred) == 1:
                    return preferred[0]
                tied = preferred

        return tied[0]  # declaration order — deterministic fallback

    def prior_distribution(self) -> Counter:
        """基于历史窗口估计意图簇先验概率。"""
        counts: Counter = Counter()
        for q in self._history:
            c = self._cluster_of(q)
            if c:
                counts[c] += 1
        total = sum(counts.values()) or 1
        dist = Counter({k: v / total for k, v in counts.items()})
        return dist

    def certainty(self) -> float:
        """How confident the prior is, in ``[0, 1]`` (0 = no idea).

        The baseline run exposed that the entropy computed over
        :meth:`prior_distribution` *rose* as a conversation wandered, which
        read as "the system is getting less sure" when the metric was in
        fact counting how many different clusters had appeared. A metric
        that can only move one way is not a certainty metric.

        Three ingredients, each aimed at a failure the baseline measured:

        * **coverage** — an unclassifiable window carries no evidence at
          all, so it must score 0. Previously ``None`` was silently dropped
          from the denominator, which made a window of pure gibberish look
          like it simply had nothing to say rather than that we understood
          nothing.
        * **top-1 share** — the honest reading of "how concentrated is the
          belief". A single intent gives 1.0; five different ones give ~0.2.
        * **sample sufficiency** — one observation is not evidence of a
          stable intent, so the score is scaled by how full the window is.

        The product is monotone in the right direction: talking about one
        thing raises it, wandering lowers it, and gibberish zeroes it.
        """
        if not self._history:
            return 0.0
        clusters = [c for c in (self._cluster_of(q) for q in self._history) if c]
        if not clusters:
            return 0.0
        counts: Counter = Counter(clusters)
        total = sum(counts.values())
        top_share = counts.most_common(1)[0][1] / total
        coverage = total / len(self._history)
        sufficiency = min(1.0, total / max(1, self._window))
        return round(top_share * coverage * sufficiency, 4)

    def entropy(self) -> float:
        """Shannon entropy of the prior in bits (0 = fully determined).

        Kept alongside :meth:`certainty` because the two answer different
        questions: entropy measures how spread the belief is, certainty also
        accounts for whether there is enough evidence to hold a belief. A
        single observation has entropy 0 but low certainty — both readings
        are wanted, so both are exposed rather than one being derived from
        the other.
        """
        dist = self.prior_distribution()
        total = sum(dist.values())
        if total <= 0:
            return 0.0
        h = 0.0
        for p in dist.values():
            q = p / total
            if q > 0:
                h -= q * math.log2(q)
        return round(h, 4)

    def predict(self, query: str) -> InferenceResult:
        """用先验预测当前查询意图，计算预测误差并给出预取/澄清提示。"""
        prior = self.prior_distribution()
        # Pass the prior as context so a tie in keyword hits defers to the
        # recent conversation instead of dict declaration order (§3.1).
        cur = self._cluster_of((query or "").lower(), context=prior)
        prior_top = prior.most_common(3)

        # ── 无法归类：这是最强的"应该问"信号，必须澄清 ──
        # 曾经的实现要求 ``cur in _INTENT_CLUSTERS`` 才产出提示，于是
        # ``cur is None`` 时两个分支都被跳过、完全沉默 —— 恰恰是最该
        # 开口的场景（用户说的东西我们一个字都没读懂）。基线实测中
        # 4 轮纯乱码零澄清，这个分支就是原因。
        if cur is None:
            return InferenceResult(
                predicted_cluster=None,
                prediction_error=self._error_for_unclassifiable(),
                confirm=False,
                clarify_hint=_UNCLASSIFIABLE_CLARIFY,
                prior_top=prior_top,
            )

        if not prior:  # 无任何先验（首轮）—— 视为中性，不强预取也不强澄清
            return InferenceResult(
                predicted_cluster=cur,
                prediction_error=0.5,
                confirm=False,
                clarify_hint=_INTENT_CLUSTERS[cur]["clarify"],
                prior_top=prior_top,
            )

        error = self._cluster_error(cur, prior)
        confirm = error <= _CONFIRM_THRESHOLD
        prefetch_hint = ""
        clarify_hint = ""
        if confirm:
            spec = _INTENT_CLUSTERS[cur]
            prefetch_hint = (f"预测你接下来可能需要：{spec['prefetch_tool']}。"
                             f"（与近期意图一致，可提前准备）")
        else:
            clarify_hint = (f"当前话题与近期不一致（预测误差 {error:.2f} > "
                            f"阈值 {_CONFIRM_THRESHOLD}）。先确认：{_INTENT_CLUSTERS[cur]['clarify']}")

        return InferenceResult(
            predicted_cluster=cur,
            prediction_error=error,
            confirm=confirm,
            prefetch_hint=prefetch_hint,
            clarify_hint=clarify_hint,
            prior_top=prior_top,
        )

    def _error_for_unclassifiable(self) -> float:
        """Error for a query no cluster matched — deliberately the maximum.

        Returning a confidently "small" error here would tell the caller the
        prediction was fine when in fact nothing was predicted. There is no
        partial credit for failing to parse, so this is a hard 1.0; the
        outcome channel in :meth:`outcome_error` is what refines it later
        with real evidence.
        """
        return 1.0

    def _cluster_error(self, cur: str, prior: Counter) -> float:
        """Prediction error for a classifiable query, in ``[0, 1]``.

        Two components, because "did this look consistent?" and "was I
        actually right?" are different questions and neither subsumes the
        other:

        * **geometric** — ``1 - p(cur)``, the share of the window supporting
          the intent just predicted. The previous formula was ``1 - top_p``
          when the query matched the prior mode and ``top_p`` when it did
          not; with a single-cluster window (``top_p == 1.0``) that collapses
          to exactly ``{0.0, 1.0}``, a two-valued switch rather than a
          deviation. The baseline histogram showed 13 of 26 turns at 0.000
          and 4 at 1.000 with nothing between, which makes any variance
          taken over it meaningless.
        * **measured** — :meth:`outcome_error`, the rolling fraction of
          recent predictions the user actually corrected. Absent until real
          turns resolve, which is why it is blended in rather than replacing
          the geometric term.

        The blend is a weighted mean with the measured component capped at
        half the total, so the geometry still anchors a cold system while a
        persistent record of being wrong can still move the number. Once the
        outcome channel is populated, its variance is a quantity ``1/var``
        can legitimately be taken over — see :meth:`outcome_series`.
        """
        share = float(prior.get(cur, 0.0))
        geometric = 1.0 - share
        measured = self.outcome_error()
        if measured is None:
            return round(min(1.0, max(0.0, geometric)), 3)
        blended = 0.5 * geometric + 0.5 * measured
        return round(min(1.0, max(0.0, blended)), 3)

    def reset(self) -> None:
        self._history.clear()
        self._fingerprint = None
        self._outcomes.clear()

    # ── 长期用户模型（跨会话持久化） ──
    def distribution(self) -> dict[str, float]:
        """导出当前意图先验分布（供持久化到经验库）。"""
        return dict(self.prior_distribution())

    def from_distribution(self, dist: dict[str, float]) -> None:
        """从持久化的分布回灌先验（冷启动 / 跨会话恢复）。

        Args:
            dist: {cluster: prob} —— 由 ``distribution()`` 产出或经验库读回。
        """
        if not dist:
            return
        # 用分布重建历史窗口：按比例重复代表性查询，使 prior_distribution()
        # 复现该分布（近似）。这里直接喂入对应簇各一个样例查询即可驱动计数。
        total = sum(dist.values()) or 1.0
        for cluster, p in dist.items():
            spec = _INTENT_CLUSTERS.get(cluster)
            if not spec:
                continue
            # 取该簇第一个关键词作为代表查询，重复次数 ~ 概率*window（至少 1）
            rep = spec["keywords"][0]
            n = max(1, int(round(p / total * self._window)))
            for _ in range(n):
                self._history.append(rep)

    def personalization_hint(self) -> str:
        """导出"长期用户偏好"提示文本（冷启动首轮注入 system）。

        基于从经验库恢复的跨会话意图先验，凝练成一句面向模型的个性化提示，
        使 agent 在 cold-start 时即知晓该用户的历史意图倾向，缩短首轮往返。
        无先验或先验过弱时返回空串（不注入）。
        """
        dist = self.prior_distribution()
        if not dist:
            return ""
        top = dist.most_common(2)
        # 仅当主导簇占比 >= 0.5（有明确倾向）才注入，避免噪声偏好
        if top[0][1] < 0.5:
            return ""
        labels = {
            "coding": "代码/工程类任务",
            "analysis": "分析/诊断类任务",
            "search": "信息检索类任务",
            "writing": "写作/文案类任务",
            "planning": "规划/方案类任务",
            "design": "设计/架构类任务",
            "growth": "成长/目标类话题",
        }
        parts = [f"{labels.get(c, c)}({p:.0%})" for c, p in top]
        return (f"长期先验：该用户历史更倾向 {parts[0]}"
                + (f"，其次 {parts[1]}" if len(parts) > 1 else "")
                + "。首轮回应可据此预设语境，但需以本轮实际查询为准。")


def personalization_hint_from_dist(dist: dict) -> str:
    """模块级：由意图分布 dict 生成个性化提示（供认知状态聚合，无需活动实例）。"""
    if not dist:
        return ""
    items = sorted(dist.items(), key=lambda kv: kv[1], reverse=True)[:2]
    if items[0][1] < 0.5:
        return ""
    labels = {
        "coding": "代码/工程类任务",
        "analysis": "分析/诊断类任务",
        "search": "信息检索类任务",
        "writing": "写作/文案类任务",
        "planning": "规划/方案类任务",
        "design": "设计/架构类任务",
        "growth": "成长/目标类话题",
    }
    parts = [f"{labels.get(c, c)}({p:.0%})" for c, p in items]
    return (f"长期先验：该用户历史更倾向 {parts[0]}"
            + (f"，其次 {parts[1]}" if len(parts) > 1 else "")
            + "。首轮回应可据此预设语境，但需以本轮实际查询为准。")


# 模块级单例（per-process 维护意图先验）
_default_prior: Optional[IntentPrior] = None


def get_prior() -> IntentPrior:
    global _default_prior
    if _default_prior is None:
        _default_prior = IntentPrior()
    return _default_prior


# ── 长期用户模型持久化（跨会话意图先验） ──
_USER_MODEL_TYPE = "user_model"


def save_user_model(store, user_id: str, prior: IntentPrior) -> bool:
    """把用户意图先验持久化到经验库（覆盖式：先删旧的 user_model 记录）。

    Args:
        store: ExperienceStore 实例（通常 ``get_experience_store()``）。
        user_id: 用户/会话标识（用于隔离不同用户的长期模型）。
        prior: 当前 IntentPrior 实例。
    Returns:
        是否写入成功。
    """
    if store is None or not getattr(store, "enabled", False):
        return False
    try:
        prior_dist = prior.distribution()
        if not prior_dist:
            return False  # 无先验不写
        # 清理该用户的旧 user_model 记录（覆盖式更新）
        for rec in store.all_records():
            if rec.task_type == _USER_MODEL_TYPE and rec.intent_summary == f"user:{user_id}":
                rec.key_params = {"prior": prior_dist, "superseded": True,
                                   "updated_at": __import__("time").time()}
                rec.outcome = __import__("yanzhiti.agents.experience.schema",
                                          fromlist=["TaskOutcome"]).TaskOutcome.FAILURE
        rec = _build_user_model_record(user_id, prior_dist)
        return bool(store.put(rec))
    except Exception as exc:  # noqa: BLE001 — 持久化失败不打断对话，但必须留痕
        _record_silent_failure("active_inference.save_user_model", exc)
        return False


def load_user_model(store, user_id: str, prior: IntentPrior) -> bool:
    """从经验库载入该用户的长期意图先验，回灌到 prior（冷启动预测）。

    Args:
        store: ExperienceStore 实例。
        user_id: 用户/会话标识。
        prior: 待填充的 IntentPrior 实例（原地修改）。
    Returns:
        是否成功载入（找到且非空）。
    """
    if store is None or not getattr(store, "enabled", False):
        return False
    try:
        best = None
        best_t = -1.0
        for rec in store.all_records():
            if rec.task_type != _USER_MODEL_TYPE:
                continue
            if rec.intent_summary != f"user:{user_id}":
                continue
            kp = rec.key_params or {}
            if kp.get("superseded"):
                continue
            t = float(kp.get("updated_at", rec.created_at or 0.0))
            if t > best_t:
                best, best_t = kp.get("prior"), t
        if best:
            prior.from_distribution(best)
            return True
        return False
    except Exception as exc:  # noqa: BLE001 — 冷启动失败只回退到无先验，但必须留痕
        _record_silent_failure("active_inference.load_user_model", exc)
        return False


def _build_user_model_record(user_id: str, prior_dist: dict) -> "object":
    from yanzhiti.agents.experience.schema import (
        ExperienceRecord,
        TaskOutcome,
    )
    import time

    return ExperienceRecord(
        task_signature=ExperienceRecord.compute_signature(f"user:{user_id}", _USER_MODEL_TYPE),
        intent_summary=f"user:{user_id}",
        task_type=_USER_MODEL_TYPE,
        user_query=f"long-term intent prior for {user_id}",
        outcome=TaskOutcome.SUCCESS,
        key_params={"prior": prior_dist, "updated_at": time.time()},
    )


__all__ = [
    "InferenceResult",
    "IntentPrior",
    "enabled",
    "get_prior",
    "save_user_model",
    "load_user_model",
    "USER_MODEL_TYPE",
]

USER_MODEL_TYPE = _USER_MODEL_TYPE
