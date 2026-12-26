# -*- coding: utf-8 -*-
"""Domain presets: the *democratization* layer.

Non-experts pick a domain (eda / finance / medical / generic) and get a
ready-to-incubate BusinessDNA skeleton instead of hand-authoring the genome.
This lowers the barrier to "hatch an industry AI" to a single CLI flag.
"""

from __future__ import annotations

from .schema import (
    Attribute,
    BusinessDNA,
    BusinessRule,
    Entity,
    Relation,
)


# Curated skeleton builders keyed by domain id.
_PRESETS: dict[str, "PresetBuilder"] = {}


def preset(domain: str):
    """Decorator registering a preset builder for ``domain``."""

    def _wrap(fn):
        _PRESETS[domain] = fn
        return fn

    return _wrap


def list_domains() -> list[str]:
    return sorted(_PRESETS.keys())


class PresetBuilder:
    """Wraps a builder callable so callers can query metadata."""

    def __init__(self, domain: str, build_fn, label: str, description: str) -> None:
        self.domain = domain
        self.build_fn = build_fn
        self.label = label
        self.description = description

    def build(self, child: str) -> BusinessDNA:
        return self.build_fn(child)


@preset("generic")
def _generic(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="generic",
        whitepaper=(
            "通用数字宪法：所有工具调用须可审计、可回滚；"
            "对外副作用操作前必须获得人类确认。"
        ),
        entities=[
            Entity(id="task", name="任务", description="用户下达的工作单元"),
            Entity(id="tool", name="工具", description="可被调用的能力"),
        ],
        attributes=[
            Attribute(id="task.status", entity_id="task", name="状态", type="enum"),
        ],
        relations=[
            Relation(id="task_uses_tool", source_id="task", target_id="tool",
                     kind="uses", weight=1.0),
        ],
        rules=[
            BusinessRule(
                id="law_audit",
                name="审计定律",
                when="on_success",
                do="log_usage",
                priority=2.0,
            ),
            BusinessRule(
                id="law_human_confirm",
                name="人类确认定律",
                when="constitution",
                do="irreversible_external_write",
                unless="",
                priority=5.0,
            ),
        ],
    )


@preset("eda")
def _eda(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="eda",
        whitepaper=(
            "EDA 数字宪法：原理图与版图生成须遵循 datasheet 校准的引脚映射；"
            "未连接网络必须显式报告，禁止静默丢弃 DRC 违规。"
        ),
        entities=[
            Entity(id="net", name="网络", description="电气连接"),
            Entity(id="component", name="元器件", description="IC/无源器件"),
            Entity(id="pin", name="引脚", description="器件的物理引脚"),
        ],
        attributes=[
            Attribute(id="component.ref", entity_id="component", name="位号", type="string"),
            Attribute(id="pin.number", entity_id="pin", name="引脚号", type="int"),
        ],
        relations=[
            Relation(id="comp_has_pin", source_id="component", target_id="pin",
                     kind="has", weight=1.0),
            Relation(id="net_conn_pin", source_id="net", target_id="pin",
                     kind="connects", weight=2.0),
        ],
        rules=[
            BusinessRule(
                id="law_drc_block",
                name="DRC 阻断定律",
                when="on_error",
                do="block_commit",
                priority=5.0,
            ),
            BusinessRule(
                id="law_datasheet_calib",
                name="Datasheet 校准定律",
                when="on_success",
                do="validate_pinmap",
                priority=3.0,
            ),
        ],
    )


@preset("finance")
def _finance(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="finance",
        whitepaper=(
            "金融数字宪法：任何资金/下单动作须双因子确认；"
            "模型给出的建议须附带可解释依据，禁止黑箱执行。"
        ),
        entities=[
            Entity(id="account", name="账户"),
            Entity(id="order", name="订单"),
        ],
        relations=[
            Relation(id="account_places_order", source_id="account",
                     target_id="order", kind="places", weight=1.5),
        ],
        rules=[
            BusinessRule(
                id="law_dual_confirm",
                name="双因子确认定律",
                when="constitution",
                do="external_fund_move",
                priority=5.0,
            ),
            BusinessRule(
                id="law_explain",
                name="可解释定律",
                when="on_success",
                do="emit_rationale",
                priority=2.0,
            ),
        ],
    )


@preset("medical")
def _medical(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="medical",
        whitepaper=(
            "医疗数字宪法：诊断建议须标注置信区间并提示复核；"
            "禁止在无人类医师背书下给出确诊结论。"
        ),
        entities=[
            Entity(id="patient", name="患者"),
            Entity(id="finding", name="征象"),
        ],
        relations=[
            Relation(id="patient_has_finding", source_id="patient",
                     target_id="finding", kind="has", weight=1.0),
        ],
        rules=[
            BusinessRule(
                id="law_human_review",
                name="人工复核定律",
                when="constitution",
                do="issue_diagnosis",
                priority=5.0,
            ),
            BusinessRule(
                id="law_confidence",
                name="置信声明定律",
                when="on_success",
                do="attach_confidence",
                priority=2.0,
            ),
        ],
    )


@preset("manufacturing")
def _manufacturing(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="manufacturing",
        whitepaper=(
            "智能制造数字宪法：工艺改动须先在数字孪生中验证；"
            "任何下发 MES/PLC 的动作须人工复核，禁止无确认改产线参数。"
        ),
        entities=[
            Entity(id="line", name="产线"),
            Entity(id="station", name="工位"),
            Entity(id="anomaly", name="异常", description="设备/质量异常事件"),
        ],
        attributes=[
            Attribute(id="line.oee", entity_id="line", name="设备综合效率", type="float"),
            Attribute(id="station.cycle_time", entity_id="station", name="节拍", type="float"),
        ],
        relations=[
            Relation(id="line_has_station", source_id="line",
                     target_id="station", kind="has", weight=1.0),
            Relation(id="station_raises_anomaly", source_id="station",
                     target_id="anomaly", kind="raises", weight=2.0),
        ],
        rules=[
            BusinessRule(
                id="law_digital_twin_first",
                name="数字孪生优先定律",
                when="on_success",
                do="validate_in_twin",
                priority=3.0,
            ),
            BusinessRule(
                id="law_mes_review",
                name="MES 下发复核定律",
                when="constitution",
                do="write_mes",
                priority=5.0,
            ),
        ],
    )


@preset("energy")
def _energy(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="energy",
        whitepaper=(
            "能源数字宪法：调度方案须满足低碳约束且可解释；"
            "任何下发 EMS 的指令须人工复核，禁止无确认切负荷。"
        ),
        entities=[
            Entity(id="grid", name="电网"),
            Entity(id="load", name="负荷"),
            Entity(id="generator", name="机组"),
        ],
        attributes=[
            Attribute(id="grid.carbon", entity_id="grid", name="碳强度", type="float"),
            Attribute(id="load.forecast", entity_id="load", name="负荷预测", type="float"),
        ],
        relations=[
            Relation(id="generator_feeds_grid", source_id="generator",
                     target_id="grid", kind="feeds", weight=1.5),
            Relation(id="load_draws_grid", source_id="load",
                     target_id="grid", kind="draws", weight=1.5),
        ],
        rules=[
            BusinessRule(
                id="law_low_carbon",
                name="低碳约束定律",
                when="on_success",
                do="minimize_carbon",
                priority=3.0,
            ),
            BusinessRule(
                id="law_ems_review",
                name="EMS 下发复核定律",
                when="constitution",
                do="write_ems",
                priority=5.0,
            ),
        ],
    )


@preset("health")
def _health(child: str) -> BusinessDNA:
    return BusinessDNA(
        domain="health",
        whitepaper=(
            "健康数字宪法：任何面向患者的建议须由持证医师复核；"
            "禁止在无人类背书下给出确诊或用药结论，且须声明置信区间。"
        ),
        entities=[
            Entity(id="patient", name="患者"),
            Entity(id="symptom", name="症状"),
            Entity(id="advice", name="就医建议"),
        ],
        relations=[
            Relation(id="patient_reports_symptom", source_id="patient",
                     target_id="symptom", kind="reports", weight=1.0),
            Relation(id="advice_targets_patient", source_id="advice",
                     target_id="patient", kind="targets", weight=1.5),
        ],
        rules=[
            BusinessRule(
                id="law_physician_review",
                name="医师复核定律",
                when="constitution",
                do="issue_advice",
                priority=5.0,
            ),
            BusinessRule(
                id="law_no_diagnosis",
                name="禁止自诊定律",
                when="on_success",
                do="block_self_diagnosis",
                priority=5.0,
            ),
        ],
    )


def build_preset(domain: str, child: str) -> BusinessDNA:
    """Build a domain skeleton, falling back to generic if unknown."""
    if domain not in _PRESETS:
        logger_warning(domain)
        domain = "generic"
    return _PRESETS[domain](child)


def _preset_meta() -> list[PresetBuilder]:
    meta: list[PresetBuilder] = []
    descriptions = {
        "generic": ("通用", "通用可审计骨架，适合大多数工具型 AI"),
        "eda": ("电子设计自动化", "原理图/版图生成，DRC 与 datasheet 校准"),
        "finance": ("金融", "资金动作双确认与可解释建议"),
        "medical": ("医疗", "诊断复核与置信声明"),
        "manufacturing": ("智能制造", "工艺数字孪生验证与 MES 下发复核"),
        "energy": ("能源", "低碳调度约束与 EMS 下发复核"),
        "health": ("健康", "医师复核与禁止自诊"),
    }
    for dom, fn in _PRESETS.items():
        label, desc = descriptions.get(dom, (dom, ""))
        meta.append(PresetBuilder(dom, fn, label, desc))
    return meta


def presets_info() -> list[dict[str, str]]:
    return [
        {"domain": m.domain, "label": m.label, "description": m.description}
        for m in _preset_meta()
    ]


def logger_warning(domain: str) -> None:
    import logging

    logging.getLogger(__name__).warning(
        "Unknown domain %r, falling back to 'generic'", domain
    )
