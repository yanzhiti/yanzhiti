"""冻结留出基准 —— 不参与选版的 ground-truth 不变量契约。

设计依据：AIDE² 用内层看不到的留出数据算选版总分 g；arXiv 2606.28374
指出若用被改模块自己的测试当裁判，进化系统会学会「改测试比改代码便宜」。

本文件与 ``tests/unit/auto_evolve`` 的区别：
  - 那里是**被进化消费的选版信号**（fast 档）；
  - 这里是**冻结的契约**，只断言「无论怎么进化都不能坏」的结构性事实，
    由门 5.9 在快速档放行后复核，且整目录受宪法保护，daemon 不可修改。

原则：本文件不得 import 任何被测模块的可变行为实现，只 import 常量/纯函数，
并且断言应当是**长期成立**的，不随具体改进轮次变化。
"""

from __future__ import annotations

import json
import os

import pytest

from auto_evolve.engine import fitness_judge, llm_rsi
from auto_evolve.engine.harness_evolution import (
    VALID_KINDS,
    VERIFY_CONFIDENCE_FLOOR,
)
from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate


def test_redline_files_stay_protected():
    """RSI 核心自改红线不得被进化掏空。"""
    redline = set(llm_rsi._SELF_MODIFY_BLOCKLIST)
    for name in (
        "rsi_loop.py",
        "llm_rsi.py",
        "source_evolution.py",
        "fitness_judge.py",
        "git_checkpoint.py",
    ):
        assert name in redline, f"红线丢失: {name}"


def test_constitution_guard_covers_evolution_infrastructure():
    """宪法清单必须覆盖安全门与管线基础设施（防 wireheading 基石）。"""
    constitution = MetaEvolutionGate.CONSTITUTION_FILES
    for path in (
        "auto_evolve/engine/safety_classifier.py",
        "auto_evolve/engine/fitness_judge.py",
        "auto_evolve/engine/meta_evolution_gate.py",
        "auto_evolve/engine/source_evolution.py",
    ):
        assert path in constitution, f"宪法保护缺失: {path}"


def test_fitness_tiers_are_physically_distinct():
    """选版档与复核档必须物理隔离——否则冻结基准会被 fast 档污染成选版信号。"""
    tiers = {
        fitness_judge.FAST_TEST_DIR,
        fitness_judge.HELDOUT_TEST_DIR,
        fitness_judge.FROZEN_HOLDOUT_TEST_DIR,
    }
    assert len(tiers) == 3, "三档路径出现重复，选版/复核隔离被破坏"
    assert fitness_judge.FROZEN_HOLDOUT_TEST_DIR == "tests/unit/frozen_holdout"


def test_frozen_baseline_has_its_own_path(tmp_path):
    """冻结档基线必须独立于 fast/heldout 基线（分档差分前提）。"""
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path))
    paths = {
        judge.baseline_path_for(fitness_judge.FAST_TEST_DIR),
        judge.baseline_path_for(fitness_judge.HELDOUT_TEST_DIR),
        judge.baseline_path_for(fitness_judge.FROZEN_HOLDOUT_TEST_DIR),
    }
    assert len(paths) == 3, "基线路径撞车 → 跨档差分会产生假 ACCEPT"


def test_harness_kinds_are_frozen():
    """harness 四个可进化分面 H=(p, G, K, M) 是结构性契约。"""
    assert VALID_KINDS == ("prompt", "subagent", "skill", "memory")


def test_harness_verify_floor_is_positive():
    """未验证经验不得进 active：置信度下限必须 > 0（否则闸门形同虚设）。"""
    assert 0 < VERIFY_CONFIDENCE_FLOOR <= 1


def test_noop_marks_cover_known_refusal_text():
    """采纳诚实性修正的特征串不得被删——它们是账面诚实的第一道防线。"""
    from auto_evolve.engine import rsi_loop

    marks = set(rsi_loop._NOOP_RESULT_MARKS)
    for text in ("拒绝", "无配置变更", "无可修改的自身源文件"):
        assert any(text in mark for mark in marks), f"no-op 特征串丢失: {text}"


def test_evolve_prompt_declares_redline_and_gate():
    """进化提示词必须显式携带红线与小补丁协议（否则弱模型反复撞门）。"""
    prompt = llm_rsi._build_evolve_prompt(
        adopted_proposals=[],
        system_context="冻结基准检查",
    )
    assert "红线文件（绝对禁止）" in prompt
    assert "小补丁生成协议" in prompt


def test_real_archive_entries_keep_required_contract(tmp_path):
    """在**真实存档**上验证条目结构契约（非合成数据）。

    存档不存在时跳过：这是运行环境问题，不是契约被破坏。
    """
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    archive = root / "auto_evolve" / "engine" / "data" / "evolution_archive.jsonl"
    if not archive.exists():
        pytest.skip("真实存档不存在（非本仓库运行环境）")
    last_lines: list[str] = []
    with archive.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.strip():
                last_lines.append(line)
            if len(last_lines) > 64:
                last_lines.pop(0)
    assert last_lines, "存档为空"
    required = {"entry_id", "round", "proposal", "adopted", "ts"}
    for line in last_lines[-8:]:
        row = json.loads(line)
        assert required <= set(row), f"存档条目结构被破坏: {sorted(required - set(row))}"


def test_frozen_dir_is_constitution_protected():
    """冻结基准文件必须列入宪法清单，daemon 不能改判据。"""
    rel = fitness_judge.FROZEN_HOLDOUT_TEST_DIR + "/test_frozen_contracts.py"
    assert MetaEvolutionGate.is_constitution_file(rel), "冻结基准脱离宪法保护"


def test_frozen_dir_is_blocked_for_evolution_actions():
    """目录级保护：连未来新增的基准文件也不可被进化动作触碰。"""
    from auto_evolve.engine import rsi_loop

    for rel in (
        "tests/unit/frozen_holdout/test_frozen_contracts.py",
        "tests/unit/frozen_holdout/test_future_new_case.py",
    ):
        action = {"action": "modify_source_diff", "params": {"file_path": rel}}
        assert "frozen_benchmark" in rsi_loop._action_blocklist_hits(action), rel


def test_gate_59_rechecks_on_frozen_benchmark():
    """生产门 5.9 必须在 fast 放行后复核 frozen 档。

    这是接线测试：若把复核循环改回只有 heldout，本测试必须变红。
    用 AST 而非字符串搜索——注释里提到 frozen 不算接线。
    """
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    tree = ast.parse(
        (root / "auto_evolve" / "engine" / "source_evolution.py").read_text("utf-8")
    )
    inner = next(
        (n for n in ast.walk(tree)
         if isinstance(n, ast.FunctionDef) and n.name == "_evolve_inner"),
        None,
    )
    assert inner is not None, "门5.9 所在方法消失"
    # 复核循环写的是 evaluate(mode=_mode)，mode 是循环变量而非字面量，
    # 所以检查「方法体内出现的字符串常量」而不是只检查 evaluate 的关键字参数。
    strings = {
        n.value for n in ast.walk(inner)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    assert "fast" in strings
    assert "frozen" in strings, "门5.9 未接冻结基准复核（接线被断）"
    assert "heldout" in strings, "门5.9 丢失 heldout 广覆盖复核"


def test_zero_failure_is_not_fake_success(tmp_path):
    """零覆盖不能判 ACCEPT——冻结基准同样遵守 fail-closed。"""
    judge = fitness_judge.FitnessJudge(str(tmp_path), data_dir=str(tmp_path), enabled=True)
    res = judge.evaluate(mode="frozen", baseline_fails=set(), test_path="no/such/dir")
    assert res.ok is False
    assert res.verdict in {"REJECT", "UNKNOWN"}
