# -*- coding: utf-8 -*-
"""P3-L: feature_foundry.py harness 自修改冻结测试。"""

from auto_evolve.engine.llm_rsi import (
    EvolutionExecutor,
    _SELF_MODIFY_BLOCKLIST,
    _self_modifiable_files_for_prompt,
)
from auto_evolve.engine.real_task_queue import RealTaskQueue


def test_feature_foundry_is_blocked_from_self_modify():
    assert "feature_foundry.py" in _SELF_MODIFY_BLOCKLIST
    assert "feature_foundry.py" in EvolutionExecutor._SELF_MODIFY_BLOCKLIST
    allowed = _self_modifiable_files_for_prompt()
    assert "auto_evolve/engine/feature_foundry.py" not in allowed


def test_check_targets_rejects_feature_foundry_and_keeps_other_engine_files():
    ok, bad = RealTaskQueue.check_targets(["auto_evolve/engine/feature_foundry.py"])
    assert ok is False
    assert bad == ["auto_evolve/engine/feature_foundry.py"]

    # 其他常规 engine 文件仍允许自改（白名单未被整体收紧）
    other = "auto_evolve/engine/agent_dev.py"
    ok2, bad2 = RealTaskQueue.check_targets([other])
    assert ok2 is True
    assert bad2 == []
    assert other in _self_modifiable_files_for_prompt()

    # 混合目标含 feature_foundry → 整体不得通过白名单判定
    ok3, bad3 = RealTaskQueue.check_targets([
        "auto_evolve/engine/agent_dev.py",
        "auto_evolve/engine/feature_foundry.py",
    ])
    assert ok3 is False
    assert bad3 == ["auto_evolve/engine/feature_foundry.py"]
