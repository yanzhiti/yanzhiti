# -*- coding: utf-8 -*-
"""蓝图 P1-D 世界模型结构化 + 认知状态聚合（test_p1d_world_model_cognitive_state）。

验证：
1. simulate_struct 对无/低/高/危险风险工具返回正确结构化结果；
2. SimulationResult 往返序列化；
3. load_world_model_log 读不到文件返回 []；
4. build_cognitive_state 在无持久化数据时不抛错并返回各开关字段。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from yanzhiti.agents.world_model_plan import (  # noqa: E402
    simulate_struct,
    SimulationResult,
    risk_label,
    load_world_model_log,
)
from yanzhiti.agents.cognitive_state import build_cognitive_state  # noqa: E402


def test_simulate_struct_low_risk_is_empty():
    res = simulate_struct(tool_name="read_file", params="path=/tmp/x.txt")
    assert res.risk_level <= 1
    assert res.prediction == ""


def test_simulate_struct_high_risk_has_alternative():
    res = simulate_struct(tool_name="delete_file", params="path=/important")
    assert res.risk_level >= 2
    assert res.prediction and res.alternative
    assert res.tool_name == "delete_file"


def test_simulate_struct_danger_signal():
    res = simulate_struct(tool_name="run_command", params="rm -rf /")
    assert res.risk_level == 3
    assert "高危" in res.prediction


def test_simulation_result_roundtrip():
    res = simulate_struct(tool_name="format_disk", params="dev=/dev/sda")
    back = SimulationResult.from_dict(res.to_dict())
    assert back == res
    assert risk_label(3) == "危险信号"


def test_load_world_model_log_missing_is_empty(tmp_path, monkeypatch):
    import yanzhiti.agents.world_model_plan as wm
    monkeypatch.setattr(wm, "_WM_LOG_PATH", str(tmp_path / "no.jsonl"))
    assert load_world_model_log() == []


def test_build_cognitive_state_no_crash():
    # 无持久化数据时不应抛错（各开关字段存在，分布为空）
    state = build_cognitive_state(user_id="__test__")
    assert "enabled" in state
    assert "active_inference" in state
    assert "world_model" in state
    assert "principle_coupling" in state
    assert isinstance(state["active_inference"]["user_model_prior"], dict)
