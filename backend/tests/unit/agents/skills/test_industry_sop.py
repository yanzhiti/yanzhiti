# -*- coding: utf-8 -*-
"""差距2回归：行业 SOP 容器 + 基因预设（制造/能源/健康产业纵深）。

对应《数智觉醒》"AI 点亮未来产业新赛道"（制造/能源/信息/健康）。
"""

import pytest

from yanzhiti.gene import presets

_SKILLS_ROOT = (
    __import__("pathlib").Path(__file__).resolve().parents[4]
    / "src"
    / "yanzhiti"
    / "agents"
    / "skills"
)


@pytest.mark.parametrize("domain", ["manufacturing", "energy", "health"])
def test_industry_preset_registered(domain):
    assert domain in presets.list_domains()
    dna = presets.build_preset(domain, "probe")
    assert dna.domain == domain
    assert len(dna.rules) >= 1
    assert len(dna.relations) >= 1


def test_manufacturing_preset_has_mes_review_law():
    dna = presets.build_preset("manufacturing", "x")
    assert any(r.id == "law_mes_review" for r in dna.rules)
    assert any(r.id == "law_digital_twin_first" for r in dna.rules)


def test_energy_preset_has_low_carbon_law():
    dna = presets.build_preset("energy", "x")
    assert any(r.id == "law_low_carbon" for r in dna.rules)
    assert any(r.id == "law_ems_review" for r in dna.rules)


def test_health_preset_forbids_self_diagnosis():
    dna = presets.build_preset("health", "x")
    assert any(r.id == "law_no_diagnosis" for r in dna.rules)
    assert any(r.id == "law_physician_review" for r in dna.rules)


@pytest.mark.parametrize(
    "sop_name",
    ["manufacturing-sop-zh", "energy-sop-zh", "health-sop-zh"],
)
def test_industry_sop_files_exist(sop_name):
    sop_dir = _SKILLS_ROOT / sop_name
    assert sop_dir.exists(), f"{sop_name} SOP 目录缺失"
    assert (sop_dir / "sop.yaml").exists(), f"{sop_name} 缺少 sop.yaml"


def test_industry_sop_has_human_review_gate():
    import yaml

    for sop_name in ["manufacturing-sop-zh", "energy-sop-zh", "health-sop-zh"]:
        sop_dir = _SKILLS_ROOT / sop_name
        raw = (sop_dir / "sop.yaml").read_text(encoding="utf-8")
        cfg = yaml.safe_load(raw)
        stages = cfg.get("stages", [])
        # 每套行业 SOP 至少含 1 个人工复核门禁（治理铁律）
        assert any(s.get("human_review") for s in stages), f"{sop_name} 缺少人工复核门禁"


def test_industry_sop_stage_skills_present():
    # 三套 SOP 引用的 stage skill 都应有对应 SKILL.md（编排骨架可执行）
    referenced = set()
    import yaml

    for sop_name in ["manufacturing-sop-zh", "energy-sop-zh", "health-sop-zh"]:
        cfg = yaml.safe_load(
            (_SKILLS_ROOT / sop_name / "sop.yaml").read_text(encoding="utf-8")
        )
        for s in cfg.get("stages", []):
            referenced.add(s["skill"])

    missing = [
        sk
        for sk in referenced
        if not (_SKILLS_ROOT / sk / "SKILL.md").exists()
    ]
    assert not missing, f"缺失 stage 技能: {missing}"
