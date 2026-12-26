# -*- coding: utf-8 -*-
"""技术代价与护栏注册表（Cost & Guardrail Registry）。

背景
----
技术叙事（解放叙事 / 平民化承诺 / 不可避免论）总是把"具体收益"讲得很响，
把"抽象代价"讲得很轻。历史上四次技术革命（蒸汽 / 电力 / 互联网 / AI）都重复
同一个模式：当下被污名化的反思者（卢德分子、隐私批判者），往往在代价爆发后被
追认为制度护栏的来源（GDPR 源于隐私批判）。

本模块把这种"反思者声音"显式地固化进治理层——它不是玩具，而是可被代码引用、
可审计、可对外披露的**近忧清单（near-concern registry）**。任何模块在引入一项
能力（自进化、自动布线、并行 agent、取消/重载）时，都应在此登记其已知代价与
未兑现承诺，避免"庆典继续、被碾过者被遗忘"。

设计原则
--------
1. 代价与护栏是**一等公民**：和 builtin_rules / user_rules 同级，都是治理面的一部分。
2. 近忧优先于远忧：先登记"数据劳工困境 / 几何精度残差"这类近忧，而不是只谈奇点。
3. 每条代价都必须带一个**护栏动作（mitigation）**，不能是空头抱怨。
4. 注册表可序列化为对外文档（`to_markdown`），供客户工程师质询时直接引用。

示例代价条目字段见 :class:`CostEntry`。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional

logger = logging.getLogger(__name__)


class ConcernSeverity(str, Enum):
    """近忧严重度。

    - KNOWN: 已确认存在的代价（有代码铁证）。
    - ACCEPTED: 已接受为 trade-off，带明确护栏。
    - UNRESOLVED: 尚未有护栏，需要追踪。
    """

    KNOWN = "known"
    ACCEPTED = "accepted"
    UNRESOLVED = "unresolved"


class ConcernDomain(str, Enum):
    """代价所属领域，便于按维度聚合。"""

    LABOR = "labor"                  # 数据/标注劳工、被替代的劳动
    PRECISION = "precision"          # 几何/物理精度残差
    RELIABILITY = "reliability"      # 取消/重载/状态复位不同步
    PRIVACY = "privacy"              # 数据主权与隐私
    ENERGY = "energy"                # 能耗与算力成本
    BIAS = "bias"                    # 偏见固化


@dataclass
class CostEntry:
    """一条技术代价的注册记录。

    Attributes:
        id: 稳定标识符，如 "EDA_MULTI_PIN_UNROUTED"。
        domain: 代价领域（见 :class:`ConcernDomain`）。
        title: 一句话代价描述（近忧，具体而非抽象）。
        detail: 代价的具体表现与代码/文档铁证（文件:行号或文档章节）。
        severity: 严重度（KNOWN / ACCEPTED / UNRESOLVED）。
        mitigation: 现有护栏动作；若为 UNRESOLVED 则为计划中的护栏。
        evidence: 可选的证据引用（文件路径、issue、日志片段）。
    """

    id: str
    domain: ConcernDomain
    title: str
    detail: str
    severity: ConcernSeverity = ConcernSeverity.KNOWN
    mitigation: str = ""
    evidence: str = ""


class CostGuardrailRegistry:
    """近忧注册表：集中登记系统已知代价与对应护栏。

    单例式使用：模块加载时预填平台级已知代价，运行时可被治理层查询或导出。
    """

    def __init__(self) -> None:
        self._entries: List[CostEntry] = []
        self._seed_builtin_costs()

    # ------------------------------------------------------------------
    # 注册接口
    # ------------------------------------------------------------------

    def register(self, entry: CostEntry) -> None:
        """登记一条代价；同 id 覆盖（保留最新护栏描述）。"""
        for i, existing in enumerate(self._entries):
            if existing.id == entry.id:
                self._entries[i] = entry
                logger.info(
                    "CostGuardrailRegistry: updated cost '%s' (%s)",
                    entry.id,
                    entry.severity.value,
                )
                return
        self._entries.append(entry)
        logger.info(
            "CostGuardrailRegistry: registered cost '%s' (%s)",
            entry.id,
            entry.severity.value,
        )

    def get(self, entry_id: str) -> Optional[CostEntry]:
        for e in self._entries:
            if e.id == entry_id:
                return e
        return None

    def by_domain(self, domain: ConcernDomain) -> List[CostEntry]:
        return [e for e in self._entries if e.domain == domain]

    def all(self) -> List[CostEntry]:
        return list(self._entries)

    def unresolved(self) -> List[CostEntry]:
        """返回所有尚未有护栏的代价（需追踪的近忧）。"""
        return [
            e
            for e in self._entries
            if e.severity == ConcernSeverity.UNRESOLVED
        ]

    # ------------------------------------------------------------------
    # 导出（对外披露 / 审计）
    # ------------------------------------------------------------------

    def to_markdown(self) -> str:
        """序列化为 Markdown 清单，供 CUSTOMER_ENGINEER_QUESTIONS.md 等引用。"""
        lines: List[str] = []
        for e in self._entries:
            lines.append(f"### {e.id} — {e.title}")
            lines.append("")
            lines.append(f"- **领域**: {e.domain.value}")
            lines.append(f"- **严重度**: {e.severity.value}")
            lines.append(f"- **代价**: {e.detail}")
            if e.evidence:
                lines.append(f"- **证据**: {e.evidence}")
            lines.append(f"- **护栏**: {e.mitigation or '（暂无，需追踪）'}")
            lines.append("")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 平台级已知代价（近忧优先于远忧）
    # ------------------------------------------------------------------

    def _seed_builtin_costs(self) -> None:
        """登记当前平台已确认的近忧代价。

        这些条目来自项目事故记忆与代码铁证，绝非凭空臆测。
        """
        self.register(
            CostEntry(
                id="MULTI_AGENT_CANCEL_STATE_DESYNC",
                domain=ConcernDomain.RELIABILITY,
                title="团队流取消时成员状态可能卡在 busy",
                detail=(
                    "长程协程（团队流 / 重载）被取消时，若 finally 路径未先复位成员"
                    "状态就重抛 CancelledError，cancel 传播会一并取消复位逻辑，导致"
                    "成员永久卡 busy、前端转圈。"
                ),
                severity=ConcernSeverity.ACCEPTED,
                mitigation=(
                    "取消路径必须用 asyncio.shield 包裹状态复位（force_reset / "
                    "broadcast_state），先跑完复位再 raise；见 multi_agent_manager"
                    ".cancel_all_cleanup_tasks 的 shield 契约。"
                ),
                evidence="multi_agent_manager.py:cancel_all_cleanup_tasks",
            )
        )
        self.register(
            CostEntry(
                id="EDA_MULTI_PIN_UNROUTED",
                domain=ConcernDomain.PRECISION,
                title="多引脚未布网络不会被自动补布",
                detail=(
                    "unrouted_via_router 仅处理恰好 2 引脚的未布网络；多引脚未布网络"
                    "仍保持开路，几何精度作为代价被静默牺牲。"
                ),
                severity=ConcernSeverity.UNRESOLVED,
                mitigation=(
                    "已知缺口，需在 EDA112-1 物理层模块扩展多引脚路由能力；当前在"
                    " DRC 报告中显式标注未布网络，交由人工/下游决策。"
                ),
                evidence="KicadPcbParser / unrouted_via_router 模块限制",
            )
        )
        self.register(
            CostEntry(
                id="EDA_SYMBOL_PIN_FABRICATION",
                domain=ConcernDomain.PRECISION,
                title="符号引脚映射若被库覆盖会编造连接",
                detail=(
                    "若符号库对 Custom_IC 的引脚号→功能映射不实（或自动重生成符号"
                    "覆盖校准库），按引脚号接线的模板会产生错误连接，且不易被肉眼发现。"
                ),
                severity=ConcernSeverity.ACCEPTED,
                mitigation=(
                    "以 datasheet 校准符号库 + Bug A 守卫（库已存在则跳过自动重生成）"
                    "+ custom_ic_generator 仅追加不重写，防止编造数据覆盖校准库。"
                ),
                evidence="zonal_schematic.py:_preprocess_symbols / custom_ic_generator",
            )
        )
        self.register(
            CostEntry(
                id="STREAM_CANCEL_ACK_LATENCY",
                domain=ConcernDomain.RELIABILITY,
                title="任务终止若在响应用户路径同步 await 清理会触发网关超时",
                detail=(
                    "前端 cancel → 后端同步 await process_message 清理，若内层吞掉"
                    " CancelledError，wait_for 超时后协程永久挂死，导致网关 600s 超时"
                    "与红条『任务终止失败』。"
                ),
                severity=ConcernSeverity.ACCEPTED,
                mitigation=(
                    "cancel 必须『秒回』ACK：先发『取消已发起』，清理用 "
                    "create_task 放后台并自带 wait_for 兜底，绝不在用户路径同步 await。"
                ),
                evidence="agent_ws_server._handle_cancel / 600s 网关超时事故",
            )
        )
        self.register(
            CostEntry(
                id="SELF_EVOLVING_PRUNING_RISK",
                domain=ConcernDomain.BIAS,
                title="自进化原则库剪枝可能误剪仍有价值的低分原则",
                detail=(
                    "原则周期性剪枝（低分 + 频繁失败 → 衰减移除）在缺乏充分样本时，"
                    "可能把『暂时表现差但方向正确』的原则剪掉，固化当前偏置。"
                ),
                severity=ConcernSeverity.ACCEPTED,
                mitigation=(
                    "剪枝带 enable_principle_prune / principle_prune_every 开关与"
                    "质量门禁（永不饿死、保留失败轨迹），剪枝为可观测、可回滚。"
                ),
                evidence="agent_evolving 原则剪枝机制（9c）",
            )
        )
        self.register(
            CostEntry(
                id="LOCAL_MODEL_ENERGY_COST",
                domain=ConcernDomain.ENERGY,
                title="本地大模型推理带来显著能耗与算力成本",
                detail=(
                    " diffusion / 双轨并行等范式在长上下文下算力与能耗陡增，"
                    "这部分代价在『解放叙事』中常被省略。"
                ),
                severity=ConcernSeverity.KNOWN,
                mitigation=(
                    "长上下文阈值（intelli_router_dual_track_long_context_threshold）"
                    "触发扩散范式分流；read/connect 超时与流看门狗限制无效消耗。"
                ),
                evidence="dual_track.py / 流式卡死看门狗",
            )
        )


# 模块级单例，供治理层与文档生成直接引用。
DEFAULT_COST_REGISTRY = CostGuardrailRegistry()
