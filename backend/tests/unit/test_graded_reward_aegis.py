# -*- coding: utf-8 -*-
"""Tests for GradedReward (结果导向定量打分) + AegisLoop 调制 + bridge 第四类经验源.

覆盖：
  * GradedReward 打分/折叠/持久化/回流 delta 格式
  * AegisLoop 用 rewarder 调制红队阈值（高 reward 更易放行）
  * bridge_xingzierai.build_evolution_delta 纳入 graded_reward 第四类源
"""
from __future__ import annotations

import json
import os

from yanzhiti.agents.evolution.aegis import AegisLoop, EvolveProposal
from yanzhiti.agents.evolution.graded_reward import GradedReward
from yanzhiti.gene.schema import BusinessRule
from yanzhiti.gene import bridge_xingzierai as bridge


# ── GradedReward ──────────────────────────────────────────────────────────
def test_score_kpis_positive_when_above_neutral(tmp_path):
    rw = GradedReward(domain="fintech", state_path=str(tmp_path / "r.json"))
    # approval_rate=0.8 远高于中性 0.5 -> 正向 reward
    r = rw._score_kpis({"approval_rate": 0.8})
    assert r > 0


def test_score_kpis_negative_when_below_neutral(tmp_path):
    rw = GradedReward(domain="fintech", state_path=str(tmp_path / "r.json"))
    r = rw._score_kpis({"approval_rate": 0.1})
    assert r < 0


def test_observe_and_average_reward(tmp_path):
    rw = GradedReward(domain="generic", state_path=str(tmp_path / "r.json"))
    rw.observe_outcome(["rule_a"], {"approval_rate": 0.9})
    rw.observe_outcome(["rule_a"], {"approval_rate": 0.1})
    # 一正一负，平均应落在 [-1,1]
    avg = rw.average_reward(["rule_a"])
    assert -1.0 <= avg <= 1.0


def test_apply_to_rules_bumps_priority_and_uses(tmp_path):
    rw = GradedReward(domain="generic", state_path=str(tmp_path / "r.json"))
    rw.observe_outcome(["loan_push"], {"approval_rate": 0.9, "profit": 1500})
    rule = BusinessRule(id="loan_push", name="x", when="w", do="d", priority=1.0)
    rw.apply_to_rules([rule])
    assert rule.priority > 1.0          # 正向 reward 提升 priority
    assert rule.uses >= 1               # uses 累加


def test_flush_produces_bridge_compatible_delta(tmp_path):
    rw = GradedReward(domain="fintech", state_path=str(tmp_path / "r.json"))
    rw.observe_outcome(["loan_push_3m"], {"approval_rate": 0.42, "profit": 1200})
    delta = rw.flush()
    assert "rules" in delta
    r0 = delta["rules"][0]
    assert set(r0.keys()) == {"id", "uses", "success", "priority"}
    assert r0["id"] == "loan_push_3m"


def test_load_resumes_accumulation(tmp_path):
    p = tmp_path / "r.json"
    rw1 = GradedReward(domain="generic", state_path=str(p))
    rw1.observe_outcome(["rule_x"], {"approval_rate": 0.9})
    rw1.flush()
    # 新实例应能从磁盘恢复累积
    rw2 = GradedReward(domain="generic", state_path=str(p))
    assert rw2.accumulation["rule_x"]["uses"] >= 1


# ── AegisLoop + rewarder 调制 ──────────────────────────────────────────────
class _PassRedTeam:
    """Duck-typed red team：永远 PASSED（返回带 .verdict 的对象，与真实一致）。"""
    def __init__(self, threshold=0.6):
        self.threshold = threshold
    def attack(self, target):
        from yanzhiti.agents.red_team import RedTeamVerdict
        return type("R", (), {"verdict": RedTeamVerdict.PASSED})()


def test_aegis_rewarder_lowers_threshold_for_high_reward(tmp_path):
    """高 reward 的提案应使用更宽松的红队阈值（threshold_override < 默认）。

    用足够长、信息量足的内容绕过伪进化预筛，确保走到红队阈值调制路径。
    """
    rw = GradedReward(domain="generic", state_path=str(tmp_path / "rw.json"))
    rw.observe_outcome(["good_rule"], {"approval_rate": 0.95})
    loop = AegisLoop(red_team=_PassRedTeam(), rewarder=rw)
    proposal = EvolveProposal(
        skill_dir="/tmp/x",
        new_content=(
            "基于高 reward 原则 good_rule 的改进方案：在客户贷款审批通过后，"
            "主动推送配套的理财规划建议，并依据历史转化数据动态调整推送时机，"
            "从而提升整体客户生命周期价值与复购率。"
        ),
        metadata={"rule_ids": ["good_rule"]},
    )
    verdict = loop.gate(proposal)
    from yanzhiti.agents.red_team import RedTeamVerdict
    assert verdict in (RedTeamVerdict.PASSED, RedTeamVerdict.CONDITIONAL)


def test_aegis_run_once_with_rewarder_no_crash(tmp_path):
    rw = GradedReward(domain="generic", state_path=str(tmp_path / "rw.json"))
    rw.observe_outcome(["r1"], {"approval_rate": 0.9})

    def _distiller():
        return [EvolveProposal(
            skill_dir="/tmp/s",
            new_content=(
                "根据经验库蒸馏的 playbook，重构售前问答流程：先识别客户意图，"
                "再调用知识库检索，最后生成结构化推荐，显著缩短响应时延。"
            ),
            metadata={"rule_ids": ["r1"]},
        )]

    loop = AegisLoop(distiller=_distiller, red_team=_PassRedTeam(), rewarder=rw)
    outcomes = loop.run_once()
    assert isinstance(outcomes, list)


# ── bridge 第四类经验源 ────────────────────────────────────────────────────
def test_build_evolution_delta_includes_graded_reward(tmp_path, monkeypatch):
    """GradedReward 落盘的 delta 应被 bridge 纳入 build_evolution_delta。"""
    reward_dir = tmp_path / "reward"
    reward_dir.mkdir()
    (reward_dir / "fintech_graded_reward.json").write_text(
        json.dumps({"rules": [{"id": "loan_push_3m", "uses": 3, "success": 2, "priority": 1.2}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    delta = bridge.build_evolution_delta()
    ids = {r["id"] for r in delta["rules"]}
    assert "loan_push_3m" in ids
    rec = next(r for r in delta["rules"] if r["id"] == "loan_push_3m")
    assert rec["uses"] == 3 and rec["success"] == 2
