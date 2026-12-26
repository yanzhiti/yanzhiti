# -*- coding: utf-8 -*-
"""元进化门（MetaEvolutionGate）测试——引擎自进化的安全闸门。

设计依据：ARCHITECTURE_SELF_EVOLUTION_ROADMAP.md 安全扩展 +
需求"让daemon能改进自己的进化机制（但不能改安全基础设施）"。

核心原则：
1. 宪法文件（安全/守卫/管线基础设施）绝对不可由daemon修改——防wireheading
2. 引擎文件（进化机制逻辑）可修改，但必须满足元进化规则：
   - M-COMPLEXITY: 修改的函数圈复杂度不得增加；新增函数CC≤16
   - M-DIFF-SIZE: 单次diff行数≤200（渐进式进化）
   - M-RATE-LIMIT: 引擎修改最小间隔+每日上限
3. 全量回归由门5.9真fitness裁判兜底（fail-closed），元进化门只做廉价前置检查
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from auto_evolve.engine.meta_evolution_gate import MetaEvolutionGate, MetaGateResult


# ── 测试用代码样本 ──────────────────────────────────────────
OLD_CODE_SIMPLE = '''def compute(x):
    if x > 0:
        return x
    return 0
'''

# 同复杂度(CC=2)，改了实现 → 非增量，应通过
NEW_CODE_CC_SAME = '''def compute(x):
    if x > 0:
        return x * 2
    return 0
'''

# 复杂度增加(CC=3>2) → 应拒绝
NEW_CODE_CC_INCREASE = '''def compute(x):
    if x > 0:
        if x > 100:
            return x * 2
        return x
    return 0
'''

# 复杂度下降(CC=1<2) → 债务偿还，应通过
NEW_CODE_CC_DECREASE = '''def compute(x):
    return max(x, 0)
'''

# 新增函数CC=3 ≤16 → 应通过
NEW_CODE_ADDED_FUNC_OK = '''def compute(x):
    if x > 0:
        return x
    return 0

def helper(a, b):
    if a and b:
        return a + b
    return 0
'''

# 新增函数CC=17 >16 → 应拒绝
_HIGH_CC_FUNC = (
    "def heavy(v):\n    r = 0\n"
    + "".join(f"    if v > {i}: r += 1\n" for i in range(1, 17))
    + "    return r\n"
)
NEW_CODE_ADDED_FUNC_HIGH_CC = OLD_CODE_SIMPLE + "\n" + _HIGH_CC_FUNC

# 删除函数 → 复杂度总体下降，应通过
NEW_CODE_FUNC_REMOVED = '''def other():
    return 42
'''


def _make_gate(tmp_path, **kwargs):
    """构造隔离的测试用元进化门。

    显式传入所有可调参数的类默认值，确保测试不受环境变量影响（hermetic）。
    """
    defaults = dict(
        project_root=str(tmp_path),
        history_path=str(tmp_path / "meta_history.jsonl"),
        min_interval_sec=1800,
        max_per_day=8,
        max_diff_lines=200,
        cc_increase_tolerance=0,
        cc_increase_ratio=1.0,
    )
    defaults.update(kwargs)
    return MetaEvolutionGate(**defaults)


# ── 宪法守卫 ────────────────────────────────────────────────
class TestMetaEvolutionConstitution:
    """宪法文件绝对不可修改——防wireheading。"""

    def test_constitution_file_rejected(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/safety_classifier.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-CONSTITUTION"

    def test_is_constitution_file_for_safety_infra(self, tmp_path):
        gate = _make_gate(tmp_path)
        for f in (
            "auto_evolve/engine/safety_classifier.py",
            "auto_evolve/engine/compilation_guard.py",
            "auto_evolve/engine/architecture_fitness.py",
            "auto_evolve/engine/fitness_judge.py",
            "auto_evolve/engine/meta_evolution_gate.py",
            "auto_evolve/engine/source_evolution.py",
            "auto_evolve/engine/invariants.py",
            "auto_evolve/engine/git_checkpoint.py",
            "auto_evolve/engine/blue_green_deployer.py",
            "auto_evolve/engine/config.py",
            "auto_evolve/engine/rsi_daemon.py",
            "rsi_watchdog.py",
        ):
            assert gate.is_constitution_file(f), f"{f} 应为宪法文件"

    def test_is_meta_evolvable_for_engine_mechanism(self, tmp_path):
        gate = _make_gate(tmp_path)
        # 进化机制逻辑文件 → 可元进化
        for f in (
            "auto_evolve/engine/rsi_loop.py",
            "auto_evolve/engine/llm_rsi.py",
            "auto_evolve/engine/discovery_loop.py",
            "auto_evolve/engine/json_parser.py",
            "auto_evolve/engine/agent_dev.py",
        ):
            assert gate.is_meta_evolvable(f), f"{f} 应可元进化"
            assert not gate.is_constitution_file(f)
        # 宪法文件不可元进化
        assert not gate.is_meta_evolvable("auto_evolve/engine/safety_classifier.py")
        # 非引擎文件不可元进化（走正常管线）
        assert not gate.is_meta_evolvable("src/yanzhiti/chat.py")
        # 数据文件不可元进化
        assert not gate.is_meta_evolvable("auto_evolve/engine/data/evolution_state.jsonl")

    def test_constitution_reject_does_not_consume_quota(self, tmp_path):
        gate = _make_gate(tmp_path)
        gate.evaluate(
            "auto_evolve/engine/safety_classifier.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert len(gate.load_history()) == 0


# ── 复杂度非增量规则 ────────────────────────────────────────
class TestMetaEvolutionComplexity:
    """M-COMPLEXITY: 修改函数CC不得增加；新增函数CC≤16。"""

    def test_cc_same_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason

    def test_cc_increase_rejected(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_INCREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"

    def test_cc_decrease_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_DECREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason

    def test_added_func_within_threshold_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_ADDED_FUNC_OK, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason

    def test_added_func_high_cc_rejected(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_ADDED_FUNC_HIGH_CC, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"

    def test_removed_func_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_FUNC_REMOVED, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason

    def test_new_engine_file_low_cc_passes(self, tmp_path):
        """引擎新文件（磁盘不存在）：所有函数视为新增，CC≤16通过。"""
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/new_module.py",
            NEW_CODE_ADDED_FUNC_OK, old_code=None,
        )
        assert res.passed, res.reason

    def test_new_engine_file_high_cc_rejected(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/new_module.py",
            _HIGH_CC_FUNC, old_code=None,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"


# ── 放宽复杂度模式（快速自进化） ────────────────────────────
class TestMetaEvolutionRelaxedComplexity:
    """CC容忍度放宽：允许有界复杂度增加，适配推理型模型整文件改写倾向。

    背景：Ark推理型模型（deepseek-v4-pro等）倾向整文件重构，函数CC常+1~+3，
    被严格M-COMPLEXITY全拦。放宽为"有界增加"：cc ≤ max(base+tolerance, base*ratio)。
    默认 tolerance=0/ratio=1.0 → 与严格模式完全等价（向后兼容）。
    """

    def test_cc_increase_within_tolerance_passes(self, tmp_path):
        """tolerance=4: CC 2→3 在容忍范围内，应通过。"""
        gate = _make_gate(tmp_path, cc_increase_tolerance=4)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_INCREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason

    def test_cc_increase_beyond_tolerance_rejected(self, tmp_path):
        """tolerance=4: CC 2→8 超出容忍范围，应拒绝。"""
        gate = _make_gate(tmp_path, cc_increase_tolerance=4)
        # CC=8: 7个if分支
        big_cc = (
            "def compute(x):\n"
            + "".join(f"    if x > {i}: x += 1\n" for i in range(1, 8))
            + "    return x\n"
        )
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            big_cc, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"

    def test_cc_ratio_allows_proportional_increase(self, tmp_path):
        """ratio=1.5: CC 10→15 比例内允许，CC 10→16 超比例拒绝。"""
        # 构造 CC=10 的基线函数（9个if）
        old_high = (
            "def compute(x):\n    r = 0\n"
            + "".join(f"    if x > {i}: r += 1\n" for i in range(1, 10))
            + "    return r\n"
        )
        # CC=15（14个if）→ int(10*1.5)=15，允许
        new_15 = (
            "def compute(x):\n    r = 0\n"
            + "".join(f"    if x > {i}: r += 1\n" for i in range(1, 15))
            + "    return r\n"
        )
        gate = _make_gate(tmp_path, cc_increase_ratio=1.5)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            new_15, old_code=old_high,
        )
        assert res.passed, res.reason

    def test_cc_ratio_beyond_rejected(self, tmp_path):
        """ratio=1.5: CC 10→16 超出 int(10*1.5)=15，应拒绝。"""
        old_high = (
            "def compute(x):\n    r = 0\n"
            + "".join(f"    if x > {i}: r += 1\n" for i in range(1, 10))
            + "    return r\n"
        )
        new_16 = (
            "def compute(x):\n    r = 0\n"
            + "".join(f"    if x > {i}: r += 1\n" for i in range(1, 16))
            + "    return r\n"
        )
        gate = _make_gate(tmp_path, cc_increase_ratio=1.5)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            new_16, old_code=old_high,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"

    def test_tolerance_and_ratio_take_max(self, tmp_path):
        """tolerance=2, ratio=2.0: allowed = max(2+2, 2*2) = 4，CC 2→4通过，2→5拒绝。"""
        gate = _make_gate(tmp_path, cc_increase_tolerance=2, cc_increase_ratio=2.0)
        # CC=4（3个if）
        new_4 = (
            "def compute(x):\n"
            + "".join(f"    if x > {i}: x += 1\n" for i in range(1, 4))
            + "    return x\n"
        )
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            new_4, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed, res.reason
        # CC=5（4个if）→ 超 max(4,4)=4
        new_5 = (
            "def compute(x):\n"
            + "".join(f"    if x > {i}: x += 1\n" for i in range(1, 5))
            + "    return x\n"
        )
        res2 = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            new_5, old_code=OLD_CODE_SIMPLE,
        )
        assert not res2.passed
        assert res2.rule_id == "M-COMPLEXITY"

    def test_default_tolerance_zero_still_strict(self, tmp_path):
        """默认 tolerance=0/ratio=1.0 → CC增加仍被拒（向后兼容）。"""
        gate = _make_gate(tmp_path)  # 不传放宽参数
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_INCREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-COMPLEXITY"

    def test_relaxed_mode_credential_manager_case(self, tmp_path):
        """复现实战场景：credential_manager CC 3→4 被拦，放宽后应通过。"""
        old_cc3 = (
            "def check(v):\n"
            "    if v is None:\n"
            "        return False\n"
            "    if v < 0:\n"
            "        return False\n"
            "    return True\n"
        )
        new_cc4 = (
            "def check(v):\n"
            "    if v is None:\n"
            "        return False\n"
            "    if v < 0:\n"
            "        return False\n"
            "    if v > 1000:\n"
            "        return False\n"
            "    return True\n"
        )
        # 严格模式 → 拒绝
        strict = _make_gate(tmp_path)
        res_strict = strict.evaluate(
            "auto_evolve/engine/credential_manager.py",
            new_cc4, old_code=old_cc3,
        )
        assert not res_strict.passed
        # 放宽模式 tolerance=4 → 通过
        relaxed = _make_gate(tmp_path, cc_increase_tolerance=4)
        res_relaxed = relaxed.evaluate(
            "auto_evolve/engine/credential_manager.py",
            new_cc4, old_code=old_cc3,
        )
        assert res_relaxed.passed, res_relaxed.reason


# ── 环境变量配置（快速模式开关） ────────────────────────────
class TestMetaEvolutionEnvConfig:
    """环境变量覆盖元进化门参数——启动脚本配置快速模式，无需改代码。

    YZT_META_MAX_DIFF_LINES / YZT_META_MIN_INTERVAL_SEC / YZT_META_MAX_PER_DAY
    YZT_META_CC_TOLERANCE / YZT_META_CC_RATIO
    显式构造参数优先于环境变量；环境变量优先于类默认值。
    """

    def _make_gate_no_override(self, tmp_path, **kwargs):
        """构造不传可调参数的gate（让环境变量/类默认值生效）。"""
        return MetaEvolutionGate(
            project_root=str(tmp_path),
            history_path=str(tmp_path / "meta_history.jsonl"),
            **kwargs,
        )

    def test_env_max_diff_lines(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YZT_META_MAX_DIFF_LINES", "500")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.max_diff_lines == 500

    def test_env_min_interval_sec(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YZT_META_MIN_INTERVAL_SEC", "60")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.min_interval_sec == 60

    def test_env_max_per_day(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YZT_META_MAX_PER_DAY", "50")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.max_per_day == 50

    def test_env_cc_tolerance(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YZT_META_CC_TOLERANCE", "4")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.cc_increase_tolerance == 4

    def test_env_cc_ratio(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YZT_META_CC_RATIO", "1.5")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.cc_increase_ratio == 1.5

    def test_explicit_param_overrides_env(self, tmp_path, monkeypatch):
        """显式构造参数优先于环境变量。"""
        monkeypatch.setenv("YZT_META_MAX_DIFF_LINES", "999")
        gate = MetaEvolutionGate(
            project_root=str(tmp_path),
            history_path=str(tmp_path / "meta_history.jsonl"),
            max_diff_lines=300,
        )
        assert gate.max_diff_lines == 300

    def test_no_env_no_param_uses_class_default(self, tmp_path, monkeypatch):
        """无环境变量+无构造参数 → 类默认值。"""
        for var in (
            "YZT_META_MAX_DIFF_LINES", "YZT_META_MIN_INTERVAL_SEC",
            "YZT_META_MAX_PER_DAY", "YZT_META_CC_TOLERANCE", "YZT_META_CC_RATIO",
        ):
            monkeypatch.delenv(var, raising=False)
        gate = self._make_gate_no_override(tmp_path)
        assert gate.max_diff_lines == MetaEvolutionGate.MAX_DIFF_LINES
        assert gate.min_interval_sec == MetaEvolutionGate.MIN_INTERVAL_SEC
        assert gate.max_per_day == MetaEvolutionGate.MAX_PER_DAY
        assert gate.cc_increase_tolerance == MetaEvolutionGate.CC_INCREASE_TOLERANCE
        assert gate.cc_increase_ratio == MetaEvolutionGate.CC_INCREASE_RATIO

    def test_invalid_env_value_falls_back_to_default(self, tmp_path, monkeypatch):
        """环境变量非数字 → 回退类默认值（fail-safe）。"""
        monkeypatch.setenv("YZT_META_MAX_DIFF_LINES", "not_a_number")
        gate = self._make_gate_no_override(tmp_path)
        assert gate.max_diff_lines == MetaEvolutionGate.MAX_DIFF_LINES


# ── diff限幅 ────────────────────────────────────────────────
class TestMetaEvolutionDiffSize:
    """M-DIFF-SIZE: 单次diff行数≤MAX_DIFF_LINES，强制渐进去。"""

    def test_small_diff_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed

    def test_huge_diff_rejected(self, tmp_path):
        gate = _make_gate(tmp_path, max_diff_lines=200)
        # 250行新增（125个简单函数，CC都=1，复杂度规则不拦）
        big_new = OLD_CODE_SIMPLE + "\n" + "".join(
            f"def g{i}(v):\n    return {i}\n" for i in range(125)
        )
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            big_new, old_code=OLD_CODE_SIMPLE,
        )
        assert not res.passed
        assert res.rule_id == "M-DIFF-SIZE"


# ── 速率限制 ────────────────────────────────────────────────
class TestMetaEvolutionRateLimit:
    """M-RATE-LIMIT: 引擎修改最小间隔+每日上限。"""

    def test_first_evaluation_passes(self, tmp_path):
        gate = _make_gate(tmp_path, min_interval_sec=3600)
        res = gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed
        # 通过的评估仅记录尝试（配额延迟消耗：不写 evaluated）
        hist = gate.load_history()
        assert len(hist) == 1
        assert hist[0]["status"] == "attempted"

    def test_second_within_interval_rejected(self, tmp_path):
        gate = _make_gate(tmp_path, min_interval_sec=3600)
        gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        # 配额延迟消耗：consume_quota 后 min_interval 才生效
        gate.consume_quota("auto_evolve/engine/rsi_loop.py")
        res2 = gate.evaluate(
            "auto_evolve/engine/discovery_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert not res2.passed
        assert res2.rule_id == "M-RATE-LIMIT"

    def test_daily_cap_enforced(self, tmp_path):
        gate = _make_gate(tmp_path, min_interval_sec=0, max_per_day=2)
        assert gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        ).passed
        gate.consume_quota("auto_evolve/engine/rsi_loop.py")
        assert gate.evaluate(
            "auto_evolve/engine/discovery_loop.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        ).passed
        gate.consume_quota("auto_evolve/engine/discovery_loop.py")
        res3 = gate.evaluate(
            "auto_evolve/engine/agent_dev.py",
            NEW_CODE_CC_SAME, old_code=OLD_CODE_SIMPLE,
        )
        assert not res3.passed
        assert res3.rule_id == "M-RATE-LIMIT"

    def test_rejected_evaluation_does_not_consume_quota(self, tmp_path):
        gate = _make_gate(tmp_path, min_interval_sec=0, max_per_day=8)
        # 复杂度增加被拒 → 不消耗配额
        gate.evaluate(
            "auto_evolve/engine/rsi_loop.py",
            NEW_CODE_CC_INCREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert len(gate.load_history()) == 0

    def test_record_adoption(self, tmp_path):
        gate = _make_gate(tmp_path)
        gate.record_adoption(
            "auto_evolve/engine/rsi_loop.py",
            checkpoint="abc123", description="测试采纳",
        )
        hist = gate.load_history()
        assert any(e["status"] == "adopted" for e in hist)


# ── 放行与结果 ──────────────────────────────────────────────
class TestMetaEvolutionPassthrough:
    """非引擎文件放行（由正常管线处理，不消耗元进化配额）。"""

    def test_non_engine_file_passes(self, tmp_path):
        gate = _make_gate(tmp_path)
        res = gate.evaluate(
            "src/yanzhiti/chat.py",
            NEW_CODE_CC_INCREASE, old_code=OLD_CODE_SIMPLE,
        )
        assert res.passed
        assert len(gate.load_history()) == 0

    def test_meta_gate_result_dataclass(self):
        r = MetaGateResult(passed=True, rule_id="", reason="ok")
        assert r.passed and r.rule_id == ""
        r2 = MetaGateResult(passed=False, rule_id="M-COMPLEXITY", reason="cc up")
        assert not r2.passed and r2.rule_id == "M-COMPLEXITY"


# ── 门1c 元进化路由（source_evolution 集成） ────────────────
class TestMetaEvolutionPipelineRouting:
    """evolve() 管线门1c：宪法文件硬拦截，引擎机制文件走元进化门。"""

    def test_constitution_file_blocked_at_gate_1c(self, tmp_path):
        """宪法文件在门1c被硬拦截（防wireheading），无需落盘。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        res = ex.evolve("auto_evolve/engine/safety_classifier.py", "print(1)\n")
        assert not res.success
        assert "宪法守卫" in res.error_detail

    def test_meta_evolvable_cc_increase_blocked_by_meta_gate(self, tmp_path):
        """引擎机制文件复杂度增加 → 元进化门 M-COMPLEXITY 拒绝。"""
        from auto_evolve.engine.source_evolution import SourceCodeEvolutionExecutor
        engine_dir = tmp_path / "auto_evolve" / "engine"
        engine_dir.mkdir(parents=True, exist_ok=True)
        old = "def compute(x):\n    if x > 0:\n        return x\n    return 0\n"
        (engine_dir / "rsi_loop.py").write_text(old, encoding="utf-8")
        new = (
            "def compute(x):\n    if x > 0:\n        if x > 100:\n"
            "            return x\n        return x\n    return 0\n"
        )
        ex = SourceCodeEvolutionExecutor(str(tmp_path))
        res = ex.evolve("auto_evolve/engine/rsi_loop.py", new)
        assert not res.success
        assert "元进化门" in res.error_detail
        assert "M-COMPLEXITY" in res.error_detail

    def test_meta_gate_wired_into_evolve_pipeline(self):
        """元进化门必须真的在 evolve() 管线里被调用。

        2026-12-08 修正：evolve() 已改为记账 wrapper，门逻辑下沉到
        _evolve_inner()（见 c43449ca）。旧测试只 inspect evolve() 单函数源码，
        重构后变成假红——生产路径其实活着（evolve → _evolve_inner → meta gate）。
        改检查整条调用链的源码，四个断言一个不减，不放宽判据。
        """
        import inspect
        from auto_evolve.engine.source_evolution import (
            SourceCodeEvolutionExecutor as S,
        )
        assert "_evolve_inner" in inspect.getsource(S.evolve), (
            "evolve() 未调用 _evolve_inner，调用链断裂"
        )
        src = inspect.getsource(S.evolve) + inspect.getsource(S._evolve_inner)
        assert "is_meta_evolvable" in src, "evolve 管线未接入元进化路由"
        assert "元进化门" in src, "evolve 管线未接入元进化门"
        assert "record_adoption" in src, "evolve 管线门11未记录元进化采纳"
        assert "_fitness_judge" in src, "evolve 管线未强制真fitness裁判"