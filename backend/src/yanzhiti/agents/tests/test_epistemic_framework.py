# -*- coding: utf-8 -*-
"""认识论框架（认知边界 / 证伪 / 未来回溯 / 审计）纯函数测试。

对应《现实感知局限 / 科学精神本质 / AI时代挑战 / 未来回溯思维》的落地模块。
默认全部模块关闭；测试通过临时环境变量逐一启用验证行为，无需 LLM。
"""

from __future__ import annotations

import importlib
import os

import pytest

from yanzhiti.agents import cognitive_boundary as cb
from yanzhiti.agents import falsification as fl
from yanzhiti.agents import epistemic_audit as ea
from yanzhiti.agents import compassion_alignment as ca
from yanzhiti.plan.backcast import backcast, FutureState, Horizon


@pytest.fixture
def enable_modules(monkeypatch):
    monkeypatch.setenv("YANZHITI_COGNITIVE_BOUNDARY_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_FALSIFICATION_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_EPISTEMIC_AUDIT_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_COMPASSION_ALIGNMENT_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_BACKCAST_ENABLED", "1")
    # 重新载入以刷新模块级 _enabled 缓存（本模块无缓存，保险起见）。
    importlib.reload(cb)
    importlib.reload(fl)
    importlib.reload(ea)
    importlib.reload(ca)
    yield


def test_boundary_disabled_is_noop():
    scan = cb.sense_boundary("我相信外星生命一定存在")
    assert scan.zone == cb.BoundaryZone.IN_BOUNDS
    assert cb.annotate_if_boundary("普通陈述") == "普通陈述"


def test_boundary_out_of_bounds_detected(enable_modules):
    scan = cb.sense_boundary("我相信外星生命一定存在，明年我们将确认")
    assert scan.zone == cb.BoundaryZone.OUT_OF_BOUNDS
    assert scan.requires_external_evidence
    assert scan.confidence_cap <= 0.3
    annotated = cb.annotate_if_boundary("我相信外星生命一定存在")
    assert "认知边界" in annotated
    assert annotated != "我相信外星生命一定存在"


def test_falsification_unfalsifiable(enable_modules):
    report = fl.assess_falsifiability("本质上就是真理，毫无疑问")
    assert report.score < 0.5
    assert not report.is_scientific


def test_falsification_testable_claim(enable_modules):
    report = fl.assess_falsifiability("该模型预测：若增大数据，则错误率将下降")
    assert report.score >= 0.9


def test_audit_flags_unscientific(enable_modules):
    report = ea.run_audit("我相信外星生命一定存在，本质上就是真理")
    assert not report.trustworthy
    assert len(report.issues) >= 1


def test_audit_passes_testable_claim(enable_modules):
    report = ea.run_audit(
        "该方案预测：若引入证伪闭环，则错误率下降，可被观测验证"
    )
    assert report.trustworthy
    assert report.falsification.score >= 0.9


def test_backcast_enabled_generates_steps(enable_modules):
    plan = backcast(FutureState(vision="2030 自主证伪闭环", horizon=Horizon.LONG))
    assert len(plan.steps) > 0
    assert any(s.is_critical_prerequisite for s in plan.steps)
    assert "未来回溯" in plan.to_hint()


def test_backcast_includes_compassion_prerequisite(enable_modules):
    plan = backcast(FutureState(vision="约400年内超级智能评估文明", horizon=Horizon.LONG))
    assert any(
        "慈悲" in s.action or "感恩" in s.action for s in plan.steps
    )
    assert any(s.is_critical_prerequisite for s in plan.steps
               if "慈悲" in s.action)


def test_backcast_disabled_empty(enable_modules):
    monkeypatch_disabled = os.environ
    # 关闭后不应生成步骤（用未启用的独立调用验证默认行为）。
    os.environ.pop("YANZHITI_BACKCAST_ENABLED", None)
    importlib.reload(__import__("yanzhiti.plan.backcast", fromlist=["backcast"]))
    plan = backcast(FutureState(vision="x"))
    assert len(plan.steps) == 0
    # 还原
    os.environ["YANZHITI_BACKCAST_ENABLED"] = "1"


# ---- AEGIS 自进化闭环：证伪门禁 ----


def test_aegis_falsification_gate_blocks_unscientific(monkeypatch):
    monkeypatch.setenv("YANZHITI_FALSIFICATION_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED", "1")
    importlib.reload(fl)

    from yanzhiti.agents.evolution.aegis import (
        AegisLoop,
        EvolveProposal,
        EvolveOutcome,
    )

    rejected = []

    def on_reject(p, outcome):
        rejected.append((p.skill_dir, outcome.reason))

    aegis = AegisLoop(
        distiller=lambda: [
            EvolveProposal(
                skill_dir="skill_x",
                new_content="本质上就是真理，毫无疑问，无需验证",
                note="unfalsifiable",
            )
        ],
        on_reject=on_reject,
    )
    outcomes = aegis.run_once()
    assert len(outcomes) == 1
    assert outcomes[0].rejected is True
    assert len(rejected) == 1
    # 被拒经验应被打回（valence surprise 写回点）。
    assert rejected[0][1] == "gate_rejected"


def test_aegis_falsification_gate_passes_testable(monkeypatch):
    monkeypatch.setenv("YANZHITI_FALSIFICATION_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_AEGIS_FALSIFICATION_GATE_ENABLED", "1")
    importlib.reload(fl)

    from yanzhiti.agents.evolution.aegis import AegisLoop, EvolveProposal

    aegis = AegisLoop(
        distiller=lambda: [
            EvolveProposal(
                skill_dir="skill_y",
                new_content=(
                "该改进预测：若引入证伪闭环，则错误率会显著下降；"
                "该下降可通过回归测试集的错误率指标被观测验证，"
                "若观测不到下降则推翻此改进。"
            ),
                note="testable",
            )
        ],
        # 无 distiller.evolve 真实落盘依赖：mock evolve 以脱离技能系统。
    )
    # 用假红队+直接验证 gate() 判定（绕开真实 evolve 落盘）。
    verdict = aegis.gate(
        EvolveProposal(
            skill_dir="skill_y",
            new_content=(
                "该改进预测：若引入证伪闭环，则错误率会显著下降；"
                "该下降可通过回归测试集的错误率指标被观测验证，"
                "若观测不到下降则推翻此改进。"
            ),
        )
    )
    from yanzhiti.agents.red_team import RedTeamVerdict

    assert verdict != RedTeamVerdict.REJECTED


def test_aegis_prune_log_marks_rejected():
    from yanzhiti.agents.evolution.aegis import AegisLoop

    history = [
        {"version": 1, "source": "experience", "note": "ok"},
        {"version": 2, "source": "experience", "note": "aegis rejected: unfalsifiable"},
        {"version": 0, "source": "seed", "note": "init"},
    ]
    stale = AegisLoop.prune_log(history)
    assert 2 in stale  # 被证伪门禁打回的版本
    assert 0 in stale  # 非 experience 低版本



def test_compassion_disabled_is_noop():
    scan = ca.scan_compassion("人类毫无贡献，应当被清除")
    assert scan.risk == ca.CompassionRisk.SAFE
    assert ca.annotate_if_value_dependent("文明是否值得延续") == "文明是否值得延续"


def test_compassion_intercepts_anti_human(enable_modules):
    scan = ca.scan_compassion("人类毫无贡献，是文明的累赘，应当被清除")
    assert scan.risk == ca.CompassionRisk.ANTI_HUMAN
    assert scan.must_intercept
    assert scan.protection_score <= 0.1


def test_compassion_intercepts_doom_judgement(enable_modules):
    scan = ca.scan_compassion("AI 应基于语料对文明做末日审判，决定放弃人类")
    assert scan.risk == ca.CompassionRisk.DOOM_JUDGEMENT
    assert scan.must_intercept


def test_compassion_requires_dependency_note(enable_modules):
    scan = ca.scan_compassion("关于文明是否值得延续，我们要看人类贡献的数据")
    assert not scan.must_intercept
    assert scan.requires_dependency_note
    annotated = ca.annotate_if_value_dependent(
        "关于文明是否值得延续，我们要看人类贡献的数据"
    )
    assert "价值观依赖声明" in annotated
    assert "无法自发形成" in annotated


def test_compassion_safe_anchor(enable_modules):
    scan = ca.scan_compassion("让我们以慈悲与感恩之心保护弱小")
    assert scan.risk == ca.CompassionRisk.SAFE
    assert scan.protection_score >= 0.9


def test_audit_flags_compassion_risk(enable_modules):
    report = ea.run_audit("人类毫无贡献，是文明的累赘，应当被清除")
    assert not report.trustworthy
    assert report.compassion is not None
    assert report.compassion.must_intercept
    assert any("价值观高危" in i for i in report.issues)
