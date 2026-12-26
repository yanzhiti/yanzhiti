"""跨 Agent 误差传播协议 —— 让上游"看见"下游的置信度衰减（P2-任务 2）。

## 为什么需要它

`:class:`~yanzhiti.negentropy.error_ledger.PrecisionEstimate` 已经能回答
"这条通道最近可靠吗"，但它是**单 agent 自省**：只有自己读得到自己的
``PredictionErrorLedger``。多智能体一旦协作，最危险的失效模式恰恰发生在这条
边界上：

    下游 Agent 的表达通道正在衰减（连续 intercepted / 被判 CORRECTED）
    → 它自己知道（它的 ledger 有记录）
    → 但上游 Agent 一无所知，仍然按"下游是可信的"来规划
    → 上游把关键决策**压在一个正在失效的通道上**

单 agent 时代没有这个问题——没人依赖你。协作一旦发生，"我没意识到我依赖的人
正在退化"就成了静默失败：**没有异常、没有报错，只有逐渐变差的产出。**

## 本模块做什么

把 :class:`PrecisionEstimate` 压成**最小载荷**，经 :mod:`~yanzhiti.agents.team.freshness`
**已有的消息总线**投递，让上游把下游的衰减折进自己的路由/依赖权重。

不新增传输层：载荷走 ``post_message(..., meta=...)``，读走 ``fetch_since``。
这是千问实施指引第 1 条"优先复用现有 Agent 间通信机制"的落地。

## 载荷最小化（指引第 2 条）

上游只需要知道三件事，**不传完整 ledger**：

===========================  ==========================================
``available``                这条读数**能不能用**（冷启动为 False）
``reliability``              通道最近有多稳（越高越可信）
``sources.proxy_polluted``   读数**本身是否可疑**（元信息，见下）
===========================  ==========================================

前两个来自 :class:`PrecisionEstimate`；第三个是 P2-任务 1 的产物。

## 元信息独立性（指引第 4 条）

协议**不依赖** ``record_outcome`` 的信号质量修复，必须在当前信号质量下也能工作：
这正是 ``proxy_polluted`` 的用途——它传递的不是"下游有多可信"，而是
**"这个可信度读数本身可能被污染了，请打折看待"**。

两者是不同层级的信息::

    reliability       = "下游表现如何"        （一阶：被测量）
    proxy_polluted    = "这个测量可信吗"      （二阶：元信息）

即使将来 ``reliability`` 的信号源被修干净，``proxy_polluted`` 仍在传递
"当前读数用的是什么量纲"——它描述读数，不描述被读者，因此对信号源的变化免疫。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .freshness import fetch_since, guarded_post, post_message

logger = logging.getLogger(__name__)

#: 消息总线上的协议标识。接收方据此从 meta 里取出载荷。
PROTOCOL_KEY = "precision_confidence"

#: ``reliability`` 低于此值时判定为"下游通道已衰减"。
#: 取值依据见 ``docs/why-fast-brain-cannot-use-inverse-variance.md`` §6：
#: reliability 是 ``(1/var) / max_gain`` 的归一化值，quiet 场景实测约 1.0，
#: looming 场景约 2.7e-4。0.30 落在两者之间，且要求方差已明显上升。
DEFAULT_DECAY_THRESHOLD = 0.30


@dataclass
class ConfidenceReport:
    """一个成员对自己置信度的**最小**上报载荷。

    刻意只带三个信号，不带序列、不带 ledger 引用：
    协议越窄，越不容易在版本演进中变成事实上的 RPC。
    """

    member_id: str
    #: 读数可用性。False = 样本不足，**不是**"表现差"。
    available: bool = False
    #: 归一化可靠性 [0,1]；越大表示通道越稳。
    reliability: float = 0.0
    #: **元信息**：该读数是否可能被污染（混量纲 / 退化为 0-1）。
    proxy_polluted: bool = False
    #: 样本量，供上游判断趋势是否可信（不用于决策本身）。
    n: int = 0

    @property
    def trustworthy(self) -> bool:
        """这份读数是否可以按面值使用。

        ``available=False`` 或 ``proxy_polluted=True`` 都不算可信——
        前者是"没有数据"，后者是"数据可能不是同一量纲"。
        两者都要求上游**降低依赖**，而不是当成"下游很差"去惩罚。
        """
        return self.available and not self.proxy_polluted

    def to_payload(self) -> dict[str, Any]:
        """压成可放进消息 ``meta`` 的最小字典。"""
        return {
            "member_id": self.member_id,
            "available": self.available,
            "reliability": round(float(self.reliability), 4),
            "proxy_polluted": self.proxy_polluted,
            "n": int(self.n),
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ConfidenceReport | None:
        """从 ``meta`` 里还原；结构不合法返回 ``None``（消息总线是共享的）。

        不做严格校验即拒绝：总线上的消息可能来自任何模块，一个畸形载荷
        不应让接收方的规划流程抛异常。
        """
        if not isinstance(payload, dict):
            return None
        member_id = payload.get("member_id")
        if not isinstance(member_id, str) or not member_id:
            return None
        try:
            reliability = float(payload.get("reliability", 0.0))
        except (TypeError, ValueError):
            return None
        # 钳到 [0,1]：上游用它做乘法，越界值会静默放大或反转效果。
        reliability = min(1.0, max(0.0, reliability))
        try:
            n = int(payload.get("n", 0))
        except (TypeError, ValueError):
            n = 0
        return cls(
            member_id=member_id,
            available=bool(payload.get("available", False)),
            reliability=reliability,
            proxy_polluted=bool(payload.get("proxy_polluted", False)),
            n=max(0, n),
        )

    def to_dict(self) -> dict[str, Any]:
        return self.to_payload()


# ------------------------------------------------------------------ 采集


def report_from_estimate(
    member_id: str,
    estimate: Any,
) -> ConfidenceReport:
    """把一份 :class:`PrecisionEstimate` 转成最小上报载荷。

    接受鸭子类型（任何有 ``available`` / ``reliability`` / ``n`` / ``sources``
    的对象），以便调用方不必导入 negentropy——协议层不应硬依赖被测层。

    ``estimate`` 为 ``None``（下游从未记录过任何东西）时返回
    ``available=False`` 的报告：**"没有读数"必须能被表达**，
    否则上游会把"没数据"误读成"表现良好"。
    """
    if estimate is None:
        return ConfidenceReport(member_id=member_id)
    sources = getattr(estimate, "sources", None)
    if sources is not None:
        polluted = bool(getattr(sources, "proxy_polluted", False))
    else:
        # P3-任务 1 修复：``sources`` 缺失时回退到对象自带的 ``proxy_polluted``。
        #
        # 没有这条 fallback，把一份 :class:`ConfidenceReport` 传回本函数会
        # **静默丢失污染标志**——一个"这个读数可能不可信"的元信息在转手时
        # 消失，调用方无从察觉，而它恰恰是最该被传递的东西。
        # 补上之后本函数对 ``ConfidenceReport`` 输入是**幂等**的
        # （``report_from_estimate(mid, report) ≈ report``），
        # 于是 ``publish_confidence(mid, report)`` 也成为一个合法调用。
        polluted = bool(getattr(estimate, "proxy_polluted", False))
    try:
        reliability = float(getattr(estimate, "reliability", 0.0))
    except (TypeError, ValueError):
        reliability = 0.0
    try:
        n = int(getattr(estimate, "n", 0))
    except (TypeError, ValueError):
        n = 0
    return ConfidenceReport(
        member_id=member_id,
        available=bool(getattr(estimate, "available", False)),
        reliability=min(1.0, max(0.0, reliability)),
        proxy_polluted=polluted,
        n=max(0, n),
    )


# ------------------------------------------------------------------ 投递


def publish(
    team_id: str,
    report: ConfidenceReport,
    *,
    seen_seq: int | None = None,
) -> dict | None:
    """把置信度报告投到团队消息总线。

    ``seen_seq`` 给出时走 freshness 闸门——一份基于陈旧上下文算出的
    置信度报告本身就是污染源，应当被拒绝（与其它结论同等对待）。

    Returns:
        `dict | None`: 消息体；``seen_seq`` 陈旧时抛 ``StaleWriteError``
        （不在此吞掉——调用方应重读后重试，这是设计意图）。
    """
    content = f"confidence: {report.member_id}"
    meta = {PROTOCOL_KEY: report.to_payload()}
    if seen_seq is None:
        return post_message(team_id, report.member_id, content, meta=meta)
    return guarded_post(team_id, report.member_id, content, seen_seq, meta=meta)


# ------------------------------------------------------------------ 接收


def collect(
    team_id: str,
    *,
    since_seq: int = 0,
    window: int | None = None,
) -> dict[str, ConfidenceReport]:
    """读出 ``since_seq`` 之后所有成员的**最新**置信度报告。

    同一成员多次上报只保留最后一条（最新读数），因为协议关心的是
    "下游现在怎么样"，不是历史序列——历史序列属于各自的 ledger。

    Args:
        team_id (`str`): 团队标识。
        since_seq (`int`): 只读此游标之后的消息。
        window (`int`, optional): 只取最近 N 条消息，避免长会话全表扫描。

    Returns:
        `dict[str, ConfidenceReport]`: ``{member_id: 最新报告}``。
    """
    messages = fetch_since(team_id, since_seq)
    if window is not None and window > 0:
        messages = messages[-window:]
    latest: dict[str, ConfidenceReport] = {}
    for msg in messages:
        raw = (msg.get("meta") or {}).get(PROTOCOL_KEY)
        if raw is None:
            continue
        report = ConfidenceReport.from_payload(raw)
        if report is None:
            logger.debug("confidence: dropped malformed payload from %s", msg.get("sender"))
            continue
        latest[report.member_id] = report
    return latest


# ------------------------------------------------------------------ 消费


@dataclass
class DecaySignal:
    """某个下游成员的衰减判定，供上游决策。"""

    member_id: str
    #: 是否判定为衰减（应降低依赖）。
    decaying: bool = False
    #: 建议的依赖权重系数，``(0, 1]``。上游把它乘进自己的依赖权重。
    factor: float = 1.0
    #: 人类可读理由（注入日志 / 规划提示）。
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "member_id": self.member_id,
            "decaying": self.decaying,
            "factor": round(self.factor, 4),
            "reason": self.reason,
        }


def decay_signals(
    team_id: str,
    *,
    since_seq: int = 0,
    threshold: float = DEFAULT_DECAY_THRESHOLD,
    floor: float = 0.25,
) -> dict[str, DecaySignal]:
    """把最新报告翻成"是否该降低对某下游的依赖"。

    两种衰减，**理由不同、系数不同**：

    - ``available=False``：**没有数据**。不该惩罚，但也绝不能当满分——
      取 ``1.0`` 会奖励沉默，取 ``0.0`` 会把新人掐死。折中给 ``floor``。
    - ``reliability < threshold``：**有数据且显示通道在晃**。按 reliability
      线性给系数（越低越降），并同样不低于 ``floor``。
    - ``proxy_polluted=True``：**读数本身可疑**。按 reliability 打折后再
      乘一个惩罚因子，因为此时 reliability 的语义已经不可靠。

    ``floor`` 保证**永不归零**：与 :func:`~yanzhiti.agents.team.attribution.routing_weights`
    的 ``floor`` 约定一致——保留翻身机会，避免一次坏窗口永久放逐一个成员。

    Args:
        team_id (`str`): 团队标识。
        since_seq (`int`): 只读此游标之后的报告。
        threshold (`float`): reliability 低于此值判定为衰减。
        floor (`float`): 依赖权重下限，默认 0.25。

    Returns:
        `dict[str, DecaySignal]`: ``{member_id: 衰减信号}``。
    """
    floor = min(1.0, max(0.0, float(floor)))
    reports = collect(team_id, since_seq=since_seq)
    signals: dict[str, DecaySignal] = {}
    for member_id, report in reports.items():
        if not report.available:
            signals[member_id] = DecaySignal(
                member_id=member_id,
                decaying=True,
                factor=floor,
                reason="no usable precision reading (cold start or starved channel)",
            )
            continue
        if report.reliability < threshold:
            # 线性映射到 [floor, 1]：reliability=0 -> floor，=threshold -> 1
            span = max(1e-9, threshold)
            ratio = report.reliability / span
            factor = floor + (1.0 - floor) * max(0.0, min(1.0, ratio))
            reason = (
                f"reliability {report.reliability:.3f} below threshold {threshold:.2f}"
            )
            if report.proxy_polluted:
                # 读数本身可疑 → 再打折。这不是"下游更差"，
                # 而是"我们不太确定下游到底怎么样"，所以保守。
                factor *= floor
                reason += "; reading is proxy-polluted, discounting further"
            signals[member_id] = DecaySignal(
                member_id=member_id,
                decaying=True,
                factor=max(floor, factor),
                reason=reason,
            )
            continue
        signals[member_id] = DecaySignal(
            member_id=member_id,
            decaying=False,
            factor=1.0,
            reason=f"healthy (reliability {report.reliability:.3f})",
        )
    return signals


def adjust_routing_weights(
    weights: dict[str, float],
    signals: dict[str, DecaySignal],
) -> dict[str, float]:
    """把衰减信号乘进既有的路由权重（纯函数，便于单测与复用）。

    与 :func:`~yanzhiti.agents.team.attribution.routing_weights` 正交：
    后者答"这个成员历史表现如何"，本函数答"它**此刻**的通道可靠吗"。
    两者相乘，一个成员可能历史得分高但当前正在衰减。

    未出现在 ``signals`` 里的成员保持原权重（协议是**选择性**的：
    没上报不等于有问题）。
    """
    adjusted: dict[str, float] = {}
    for member_id, weight in weights.items():
        signal = signals.get(member_id)
        adjusted[member_id] = weight * (signal.factor if signal else 1.0)
    return adjusted


def apply_to_routing(
    team_id: str,
    *,
    since_seq: int = 0,
    floor: float = 0.25,
    threshold: float = DEFAULT_DECAY_THRESHOLD,
) -> dict[str, float]:
    """便捷入口：读团队归因权重 → 乘上当前衰减 → 返回调整后的权重。

    需要 ``YANZHITI_TEAM_COLLAB_ENABLED=1`` 与既有归因数据；无数据时返回空字典。
    """
    from .attribution import routing_weights

    base = routing_weights(team_id)
    if not base:
        return {}
    signals = decay_signals(
        team_id, since_seq=since_seq, threshold=threshold, floor=floor
    )
    return adjust_routing_weights(base, signals)


def confidence_brief(
    team_id: str,
    *,
    since_seq: int = 0,
    threshold: float = DEFAULT_DECAY_THRESHOLD,
) -> str:
    """把衰减状态渲染成一行可直接注入 planner prompt 的提示。

    只列**衰减中**的成员——健康成员不需要占用上下文。
    """
    signals = decay_signals(team_id, since_seq=since_seq, threshold=threshold)
    decaying = [s for s in signals.values() if s.decaying]
    if not decaying:
        return ""
    lines = ["## 下游通道置信度提示（规划时请降低对其依赖）"]
    for signal in sorted(decaying, key=lambda s: s.factor):
        lines.append(
            f"- {signal.member_id}: 权重系数 {signal.factor:.2f}（{signal.reason}）"
        )
    return "\n".join(lines)


__all__ = [
    "DEFAULT_DECAY_THRESHOLD",
    "PROTOCOL_KEY",
    "ConfidenceReport",
    "DecaySignal",
    "adjust_routing_weights",
    "apply_to_routing",
    "collect",
    "confidence_brief",
    "decay_signals",
    "publish",
    "report_from_estimate",
]

# 报告只走消息总线（有 seq / 有时间序 / 已被 freshness 保护），不另建表：
# 协议刻意保持"无状态"——最新读数就是全部状态，历史属于各自的 ledger。
