"""通道置信度门控 —— P2-2 协议的**第一个真实消费者**（P3-任务 1）。

## 为什么"接线"本身就是这一步的全部内容

P2-2 交付了 :mod:`~yanzhiti.agents.team.confidence`：下游能把"我的通道正在
衰减"广播到团队消息总线。协议是完整的，但交付后盘点发现——**没有任何生产
代码读过它**。信号是死的。

一个无消费者的信号有两个后果，都不是"暂时没用到"那么轻：

1. **它的缺陷不会被发现。** P2-1 的 ``proxy_polluted`` 误报（静息通道被判
   污染）正是在 P2-2 的第一个消费者上线之后才暴露的。无人读的标志位等于没写。
2. **它无法改变任何行为。** ``reliability`` 曾是常数 ``1.0``（P1-A 缺陷），
   能潜伏至今，恰恰因为它只有一个消费者；再少一个它就彻底隐身。

本模块给协议接上第一个真实消费者：**经验提示（playbook / 成功路径）注入门控**。

## 为什么选"经验提示"作为第一个消费者

``agents/experience`` 的提示注入是系统里唯一"把历史结论直接写进模型上下文"
的通道。它是**唯一会让上游直接按下游历史行动**的地方——正因如此，它也是
"通道在衰减、却仍在按旧结论行动"这一失效模式的唯一真实入口。

## 为什么门控不能直接复用 ``decay factor``

:func:`~yanzhiti.agents.team.confidence.decay_signals` 的 ``factor`` 把
``reliability ∈ [0, threshold]`` 线性压到 ``[floor, 1.0]``。于是
``reliability=0.2``（阈值 0.30）映射出的 factor 是 **0.75** —— 看上去仍然
很健康。用它做门控，门控在整个衰减区间几乎不动，是个说不出"不"的开关。

门控必须直接看**原始判据**。``factor`` 保留原用途（乘进路由权重），
两个量职责分离：``factor`` 答"该多依赖它一点还是少一点"，``GateVerdict``
答"该不该据此行动"。

## 三态词表（为 P3-任务 2 的语义统一预留接口）

===================  ==================================  ==================
状态                  含义                                 动作
===================  ==================================  ==================
``healthy``          全部门都有可用且正常的读数            放行
``degraded``         有成员沉默了（``available=False``）   放行 + 注入警示
``unhealthy``        有成员的读数**明确不可信**            拦截成功路径
===================  ==================================  ==================

``degraded`` / ``unhealthy`` 刻意区分**"没有证据"与"有反面证据"**：

    沉默（available=False）   = 我不知道 → 不该当作"差"，但也不该当作"好"
    proxy_polluted=True      = 我知道它不可信 → 正面证据，硬停
    reliability < threshold  = 我测到它在晃   → 正面证据，硬停

## 为什么"任一成员不健康就拦截"（而不是多数表决）

因为损失不对称：

- **误拦**的代价是"退回无提示的基线推理"——系统本来就能这么跑，几乎无损。
- **漏放**的代价是"按一个幻觉出来的成功路径行动"。

在 playbook→通道映射还不存在（P3-任务 2 的课题）之前，保守是唯一安全侧。

## P3-任务 2「降级」语义：**划界已落，合并不做**（2026-09-15）

系统里有两套同名三态（``healthy|degraded|unhealthy``）。P3-任务 2 的裁定是
**显式划界 + 互相引用**，而非合并：

- **本模块 = 通道级**：判据是 :data:`confidence.DEFAULT_DECAY_THRESHOLD` 之上的
  ``reliability``（**比例** ``float``）＋ ``proxy_polluted`` / ``available``。
  它回答"某通道的读数是否可信"。真实消费者 = ``react_agent``（P3-任务 1 已接）。
- **另一处 = 执行/传输级**：``AgentSight.health_check``
  （:mod:`yanzhiti.agents.decision_bus.agent_sight`）用 ``max_agent_errors``
  （**计数** ``int``，默认 ``degraded_threshold=3``）。它回答"agent 执行本身
  是否在大量抛错"。当前**无消费者**。

**为什么不合并**：``3``（计数）与 ``0.3``（比例）量纲不同，直接比较是
"3 比 0.3 大"式的**伪比较**。合并需要一张 count↔reliability 映射表，且需先有
真实分布数据——按 ``docs/precision-weighting-implementation.md`` §9.12.4 的
解禁条件，当前观察期数据（全为 ``no_signal``）尚不构成依据，故**合并暂缓**。

**互相引用**：本模块指回 ``AgentSight.health_check``，那边也指回本模块；
两侧只以文档互指，**不 import**（避免把通道级门控绑死到可观测性层）。
回退守卫见 ``tests/unit/agents/team/test_playbook_gate.py`` 的
``TestDegradationVocabBoundary``。
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .confidence import DEFAULT_DECAY_THRESHOLD, ConfidenceReport, collect
from .store import enabled as _team_enabled

logger = logging.getLogger(__name__)

#: 三态取值。与 ``AgentSight.health_check`` 的 ``healthy|degraded|unhealthy``
#: 同名同义——P3-任务 2 的统一是在**词表**层面先对齐。
GATE_HEALTHY = "healthy"
GATE_DEGRADED = "degraded"
GATE_UNHEALTHY = "unhealthy"

_ENV_ENABLED = "YANZHITI_PLAYBOOK_GATE_ENABLED"
_ENV_THRESHOLD = "YANZHITI_PLAYBOOK_GATE_THRESHOLD"

_FALSEY = ("0", "false", "no", "off")


def enabled() -> bool:
    """门控总开关。

    默认**开启**：没有任何上报时 :func:`evaluate` 直接放行，所以默认开
    不会改变既有行为——它只在信号存在时才说话。要求用户先打开开关才生效
    的门控，会重演"信号没人读"的老问题。
    """
    return os.environ.get(_ENV_ENABLED, "").strip().lower() not in _FALSEY


def gate_threshold() -> float:
    """门控使用的 ``reliability`` 阈值。

    **单一真源**：默认复用
    :data:`~yanzhiti.agents.team.confidence.DEFAULT_DECAY_THRESHOLD`，
    而不是在消费点各写一个字面量——"同一个概念、不同地方各有一个魔法数"
    正是 P3-任务 2 要消除的分裂模式。

    可用 ``YANZHITI_PLAYBOOK_GATE_THRESHOLD`` 覆盖（钳到 ``[0, 1]``；
    非法值回落默认并告警，绝不静默取一个奇怪的数）。

    Note:
        **P3-任务 2 划界（已落）**：``AgentSight.degraded_threshold`` 用的是
        **错误计数**（``int``，默认 3），与本处的 ``reliability``（``float``）
        量纲不同，直接合并会得到"3 比 0.3 大"这类**伪比较**。故两套三态
        **只对齐词表 + 显式划界，不合并**；合并需一张 count↔reliability 映射表
        及真实分布数据（§9.12.4 的解禁条件尚未满足）。反向引用见
        ``agents/decision_bus/agent_sight.py`` 的 ``AgentSight`` 类文档。
    """
    raw = os.environ.get(_ENV_THRESHOLD, "").strip()
    if not raw:
        return DEFAULT_DECAY_THRESHOLD
    try:
        return min(1.0, max(0.0, float(raw)))
    except ValueError:
        logger.warning(
            "playbook_gate: invalid %s=%r, falling back to default %.2f",
            _ENV_THRESHOLD,
            raw,
            DEFAULT_DECAY_THRESHOLD,
        )
        return DEFAULT_DECAY_THRESHOLD


@dataclass(frozen=True)
class GateVerdict:
    """门控裁决。

    ``agents/experience/retriever.py`` 按**鸭子类型**只读
    ``allow`` / ``status`` / ``reason`` —— 经验层刻意不 import 本模块，
    免得把一条"经验提示"的注入路径变成对团队层的硬依赖。
    """

    status: str = GATE_HEALTHY
    #: ``False`` = 拦截"成功路径"，只保留失败教训。
    allow: bool = True
    #: 人类可读理由，直接进注入的提示文本。
    reason: str = ""
    #: 触发拦截的成员（诊断用，不进提示文本，避免把内部 id 泄进模型上下文）。
    offenders: tuple[str, ...] = ()
    #: 原始读数摘要（观察期埋点用）。``evaluate`` 在真实评估时填入；fail-open /
    #: 空报告返回 ``None``（= "没有可观测的信号"，不应被记成一条放行事件）。
    #: 键：``min_reliability`` / ``any_polluted`` / ``silent_count`` /
    #: ``n_reports`` / ``threshold``。
    metrics: dict | None = None

    @property
    def blocked(self) -> bool:
        return not self.allow

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "allow": self.allow,
            "reason": self.reason,
            "offenders": list(self.offenders),
        }


#: 永远放行的裁决。团队未启用 / 无人上报 / 判定异常时一律用它。
ALLOW_ALL = GateVerdict()


def evaluate(
    reports: dict[str, ConfidenceReport],
    *,
    threshold: float | None = None,
) -> GateVerdict:
    """把一批置信度报告判成一个裁决（**纯函数**，本模块的可测核心）。

    判定顺序即优先级：**正面证据优先于沉默**。判定只看原始判据，
    不看 ``decay factor``（理由见模块 docstring）。

    Args:
        reports (`dict[str, ConfidenceReport]`): ``collect()`` 的产物。
        threshold (`float`, optional): reliability 阈值；``None`` 时取
            :func:`gate_threshold`。

    Returns:
        `GateVerdict`: 三态裁决。空 ``reports`` 恒为放行。
    """
    if not reports:
        # 协议是**选择性**的：没人上报 ≠ 有问题。此处绝不能拦截——
        # 否则"团队协同未开启"会静默退化成"经验学习被禁用"。
        # metrics=None：观察期应把"无信号"与"放行"区分成两类事实。
        return ALLOW_ALL

    thr = gate_threshold() if threshold is None else threshold

    # ── 观察期埋点：原始读数摘要（门控只看原始判据，不看 decay factor）──
    available = [r for r in reports.values() if r.available]
    min_reliability = min((r.reliability for r in available), default=None)
    silent = tuple(sorted(m for m, r in reports.items() if not r.available))
    metrics = {
        "min_reliability": min_reliability,
        "any_polluted": any(r.proxy_polluted for r in reports.values()),
        "silent_count": len(silent),
        "n_reports": len(reports),
        "threshold": thr,
    }

    polluted = tuple(sorted(m for m, r in reports.items() if r.proxy_polluted))
    if polluted:
        return GateVerdict(
            status=GATE_UNHEALTHY,
            allow=False,
            reason=(
                "下游读数可能被污染（混量纲或退化为 0-1），"
                f"无法据此复用历史成功路径：{', '.join(polluted)}"
            ),
            offenders=polluted,
            metrics=metrics,
        )

    noisy = tuple(
        sorted(
            m for m, r in reports.items() if r.available and r.reliability < thr
        )
    )
    if noisy:
        worst = min(reports[m].reliability for m in noisy)
        return GateVerdict(
            status=GATE_UNHEALTHY,
            allow=False,
            reason=(
                f"下游通道可靠度低于阈值 {thr:.2f}（最低 {worst:.3f}）："
                f"{', '.join(noisy)}"
            ),
            offenders=noisy,
            metrics=metrics,
        )

    if silent:
        return GateVerdict(
            status=GATE_DEGRADED,
            allow=True,
            reason=(
                f"以下下游暂无可用读数（冷启动或通道饥饿）：{', '.join(silent)}"
                " —— 历史成功路径仍然给出，但其适用性未经当前数据确认"
            ),
            offenders=silent,
            metrics=metrics,
        )

    return GateVerdict(metrics=metrics)


def make_gate(
    team_id: str,
    *,
    since_seq: int = 0,
    threshold: float | None = None,
) -> Callable[[], GateVerdict]:
    """构造一个零参门控，供上游在注入经验提示之前调用。

    三层降级，**全部返回放行**：

    1. 团队协同未开启（``YANZHITI_TEAM_COLLAB_ENABLED`` 非真）→ 直接返回放行
       门控，**且不碰数据库**（读总线会创建 SQLite 文件，白花钱）。
    2. 门控被显式关闭（``YANZHITI_PLAYBOOK_GATE_ENABLED=0``）。
    3. 读总线或判定过程抛异常。

    刻意返回一个惰性 callable 而非当场求值：门控在**注入提示的那一刻**才该
    读总线——提前读到的是一份会立刻过期的快照。
    """
    if not enabled() or not _team_enabled():
        return _allow_all

    def _gate() -> GateVerdict:
        try:
            return evaluate(
                collect(team_id, since_seq=since_seq), threshold=threshold
            )
        except Exception:
            logger.debug("playbook_gate: evaluation failed, allowing", exc_info=True)
            return ALLOW_ALL

    return _gate


def _allow_all() -> GateVerdict:
    return ALLOW_ALL


__all__ = [
    "ALLOW_ALL",
    "GATE_DEGRADED",
    "GATE_HEALTHY",
    "GATE_UNHEALTHY",
    "GateVerdict",
    "enabled",
    "evaluate",
    "gate_threshold",
    "make_gate",
]
