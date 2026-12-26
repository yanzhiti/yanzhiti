# -*- coding: utf-8 -*-
"""WeaknessCooldown / CooldownEntry TDD 测试。"""
from __future__ import annotations

import json
import os
import time

import pytest

from auto_evolve.engine.weakness_cooldown import (
    CooldownEntry,
    WeaknessCooldown,
)


# ─── CooldownEntry 数据类 ───


class TestCooldownEntry:
    """CooldownEntry 序列化/反序列化测试。"""

    def test_default_values(self):
        """默认值正确。"""
        e = CooldownEntry(weakness_type="open_fix")
        assert e.weakness_type == "open_fix"
        assert e.consecutive_ineffective == 0
        assert e.cooldown_remaining == 0
        assert e.last_strategy == ""
        assert e.last_effective_round == 0
        assert e.updated_ts == 0.0

    def test_custom_values(self):
        """自定义值正确赋值。"""
        e = CooldownEntry(
            weakness_type="tool_failure",
            consecutive_ineffective=3,
            cooldown_remaining=10,
            last_strategy="retry",
            last_effective_round=5,
            updated_ts=1234567890.0,
        )
        assert e.weakness_type == "tool_failure"
        assert e.consecutive_ineffective == 3
        assert e.cooldown_remaining == 10
        assert e.last_strategy == "retry"
        assert e.last_effective_round == 5
        assert e.updated_ts == 1234567890.0

    def test_to_dict_roundtrip(self):
        """to_dict → from_dict 往返一致。"""
        e = CooldownEntry(
            weakness_type="x",
            consecutive_ineffective=2,
            cooldown_remaining=5,
            last_strategy="patch",
            last_effective_round=7,
            updated_ts=1.0,
        )
        d = e.to_dict()
        e2 = CooldownEntry.from_dict(d)
        assert e2.weakness_type == e.weakness_type
        assert e2.consecutive_ineffective == e.consecutive_ineffective
        assert e2.cooldown_remaining == e.cooldown_remaining
        assert e2.last_strategy == e.last_strategy
        assert e2.last_effective_round == e.last_effective_round
        assert e2.updated_ts == e.updated_ts

    def test_from_dict_missing_fields_use_defaults(self):
        """from_dict 缺失字段使用默认值。"""
        d = {"weakness_type": "y"}
        e = CooldownEntry.from_dict(d)
        assert e.weakness_type == "y"
        assert e.consecutive_ineffective == 0
        assert e.cooldown_remaining == 0

    def test_from_dict_type_coercion(self):
        """from_dict 对数值字段做类型转换。"""
        d = {
            "weakness_type": "z",
            "consecutive_ineffective": "3",
            "cooldown_remaining": "10",
            "last_effective_round": "5",
            "updated_ts": "1.5",
        }
        e = CooldownEntry.from_dict(d)
        assert e.consecutive_ineffective == 3
        assert isinstance(e.consecutive_ineffective, int)
        assert e.cooldown_remaining == 10
        assert isinstance(e.cooldown_remaining, int)
        assert e.last_effective_round == 5
        assert isinstance(e.last_effective_round, int)
        assert e.updated_ts == 1.5
        assert isinstance(e.updated_ts, float)


# ─── WeaknessCooldown 核心逻辑 ───


class TestWeaknessCooldownRecord:
    """WeaknessCooldown record_result / is_cooled_down 测试。"""

    def test_record_effective_resets_counter(self, tmp_path):
        """生效结果重置连续无效计数。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, strategy="s1", round_num=1)
        assert wc._entries["w1"].consecutive_ineffective == 1
        wc.record_result("w1", effective=True, strategy="s2", round_num=2)
        assert wc._entries["w1"].consecutive_ineffective == 0
        assert wc._entries["w1"].cooldown_remaining == 0

    def test_record_ineffective_accumulates(self, tmp_path):
        """无效结果累加连续无效计数。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, round_num=1)
        wc.record_result("w1", effective=False, round_num=2)
        assert wc._entries["w1"].consecutive_ineffective == 2

    def test_threshold_triggers_cooldown(self, tmp_path):
        """连续3次无效触发冷却。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc._entries["w1"].consecutive_ineffective == 3
        assert wc._entries["w1"].cooldown_remaining == WeaknessCooldown.COOLDOWN_ROUNDS
        assert wc.is_cooled_down("w1") is True

    def test_cooldown_not_triggered_below_threshold(self, tmp_path):
        """2次无效不触发冷却。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, round_num=1)
        wc.record_result("w1", effective=False, round_num=2)
        assert wc.is_cooled_down("w1") is False

    def test_effective_clears_cooldown(self, tmp_path):
        """生效结果清除冷却状态。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc.is_cooled_down("w1") is True
        wc.record_result("w1", effective=True, round_num=10)
        assert wc.is_cooled_down("w1") is False
        assert wc._entries["w1"].cooldown_remaining == 0

    def test_strategy_preserved_on_ineffective(self, tmp_path):
        """无效结果保留策略描述。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, strategy="retry_three_times", round_num=1)
        assert wc._entries["w1"].last_strategy == "retry_three_times"

    def test_strategy_cleared_on_effective(self, tmp_path):
        """生效结果清空策略描述。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, strategy="bad", round_num=1)
        wc.record_result("w1", effective=True, round_num=2)
        assert wc._entries["w1"].last_strategy == ""

    def test_is_cooled_down_unknown_type(self, tmp_path):
        """未知弱点类型不在冷却中。"""
        wc = WeaknessCooldown(str(tmp_path))
        assert wc.is_cooled_down("nonexistent") is False


class TestWeaknessCooldownTick:
    """WeaknessCooldown tick 递减测试。"""

    def test_tick_decrements_cooldown(self, tmp_path):
        """tick 递减冷却计数器。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc._entries["w1"].cooldown_remaining == 10
        wc.tick()
        assert wc._entries["w1"].cooldown_remaining == 9

    def test_tick_to_zero_ends_cooldown(self, tmp_path):
        """tick 递减到0结束冷却（旧账本条目：纯轮数语义）。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        wc._entries["w1"].cooldown_remaining = 1
        # 2026-12-17 起新条目带墙钟截止；此处显式清零模拟旧账本条目，
        # 验证纯轮数语义的向后兼容路径。
        wc._entries["w1"].cooldown_until_ts = 0.0
        wc.tick()
        assert wc._entries["w1"].cooldown_remaining == 0
        assert wc.is_cooled_down("w1") is False

    def test_tick_does_not_go_negative(self, tmp_path):
        """tick 不会使计数器变为负数。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.tick()  # 无条目时不崩溃
        wc.record_result("w1", effective=False, strategy="bad", round_num=1)
        wc.record_result("w1", effective=False, strategy="bad", round_num=2)
        # cooldown_remaining = 0 (not yet triggered)
        wc.tick()
        assert wc._entries["w1"].cooldown_remaining == 0

    def test_tick_only_affects_active_cooldowns(self, tmp_path):
        """tick 只影响冷却中的条目。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, strategy="bad", round_num=1)
        wc.record_result("w1", effective=False, strategy="bad", round_num=2)
        wc.record_result("w1", effective=False, strategy="bad", round_num=3)
        # w1 在冷却中
        wc.record_result("w2", effective=False, round_num=1)
        # w2 不在冷却中
        wc.tick()
        assert wc._entries["w1"].cooldown_remaining == 9
        assert wc._entries["w2"].cooldown_remaining == 0


class TestWeaknessCooldownBannedStrategy:
    """WeaknessCooldown get_banned_strategy 测试。"""

    def test_banned_strategy_returns_last(self, tmp_path):
        """冷却结束后 get_banned_strategy 返回上次策略。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad_strat", round_num=i)
        # 冷却中，有策略
        assert wc.get_banned_strategy("w1") == "bad_strat"

    def test_banned_strategy_empty_when_no_entry(self, tmp_path):
        """无条目时返回空字符串。"""
        wc = WeaknessCooldown(str(tmp_path))
        assert wc.get_banned_strategy("nonexistent") == ""

    def test_banned_strategy_empty_when_no_strategy(self, tmp_path):
        """无策略记录时返回空字符串。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, round_num=1)  # no strategy
        assert wc.get_banned_strategy("w1") == ""


class TestWeaknessCooldownFilter:
    """WeaknessCooldown filter_cooled_weaknesses 测试。"""

    def test_filters_cooled_weaknesses(self, tmp_path):
        """过滤掉冷却中的弱点。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("type_a", effective=False, strategy="bad", round_num=i)
        # type_a 在冷却中
        weaknesses = [
            {"type": "type_a", "desc": "cooled"},
            {"type": "type_b", "desc": "active"},
        ]
        filtered = wc.filter_cooled_weaknesses(weaknesses)
        assert len(filtered) == 1
        assert filtered[0]["type"] == "type_b"

    def test_returns_all_when_none_cooled(self, tmp_path):
        """无冷却时返回全部弱点。"""
        wc = WeaknessCooldown(str(tmp_path))
        weaknesses = [
            {"type": "type_a", "desc": "a"},
            {"type": "type_b", "desc": "b"},
        ]
        filtered = wc.filter_cooled_weaknesses(weaknesses)
        assert len(filtered) == 2

    def test_empty_input(self, tmp_path):
        """空输入返回空列表。"""
        wc = WeaknessCooldown(str(tmp_path))
        assert wc.filter_cooled_weaknesses([]) == []


class TestWeaknessCooldownGetInfo:
    """WeaknessCooldown get_cooldown_info 测试。"""

    def test_info_includes_all_entries(self, tmp_path):
        """返回所有条目的冷却状态。"""
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("w1", effective=False, strategy="s1", round_num=1)
        for i in range(3):
            wc.record_result("w2", effective=False, strategy="s2", round_num=i)
        info = wc.get_cooldown_info()
        assert len(info) == 2
        types = {e["weakness_type"] for e in info}
        assert types == {"w1", "w2"}

    def test_banned_flag_when_cooldown_ended_with_strategy(self, tmp_path):
        """冷却结束但有策略时 banned=True。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        # 手动结束冷却
        wc._entries["w1"].cooldown_remaining = 0
        info = wc.get_cooldown_info()
        w1_info = [e for e in info if e["weakness_type"] == "w1"][0]
        assert w1_info["banned"] is True
        assert w1_info["last_strategy"] == "bad"

    def test_banned_flag_false_when_still_cooling(self, tmp_path):
        """冷却中时 banned=False。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        info = wc.get_cooldown_info()
        w1_info = [e for e in info if e["weakness_type"] == "w1"][0]
        assert w1_info["banned"] is False  # still cooling down


class TestWeaknessCooldownPersistence:
    """WeaknessCooldown JSONL 持久化测试。"""

    def test_persists_across_instances(self, tmp_path):
        """冷却状态跨实例持久化。"""
        wc1 = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc1.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc1.is_cooled_down("w1") is True

        # 新实例加载同一目录
        wc2 = WeaknessCooldown(str(tmp_path))
        assert wc2.is_cooled_down("w1") is True
        assert wc2._entries["w1"].consecutive_ineffective == 3

    def test_load_nonexistent_file(self, tmp_path):
        """文件不存在时初始化空。"""
        wc = WeaknessCooldown(str(tmp_path))
        assert len(wc._entries) == 0

    def test_tick_persists(self, tmp_path):
        """tick 变更持久化。"""
        wc1 = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc1.record_result("w1", effective=False, strategy="bad", round_num=i)
        wc1.tick()

        wc2 = WeaknessCooldown(str(tmp_path))
        assert wc2._entries["w1"].cooldown_remaining == 9

    def test_load_skips_corrupt_lines(self, tmp_path):
        """加载时跳过损坏行。"""
        path = tmp_path / "weakness_cooldown.jsonl"
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(CooldownEntry(weakness_type="ok1").to_dict()) + "\n")
            f.write("not json\n")
            f.write(json.dumps(CooldownEntry(weakness_type="ok2").to_dict()) + "\n")

        wc = WeaknessCooldown(str(tmp_path))
        assert len(wc._entries) == 2
        assert "ok1" in wc._entries
        assert "ok2" in wc._entries


class TestWeaknessIdentityGranularity:
    """冷却身份必须细分到具体实例，避免类别桶一锅端（弱点信号枯竭根因）。"""

    def test_tool_failure_key_is_tool_scoped(self, tmp_path):
        """同一 type 不同 tool 应生成不同冷却 key。"""
        key_send = WeaknessCooldown.weakness_key(
            {"type": "tool_repeated_failure", "tool": "send_email"}
        )
        key_parse = WeaknessCooldown.weakness_key(
            {"type": "tool_repeated_failure", "tool": "parse_json"}
        )
        assert key_send != key_parse
        assert "send_email" in key_send and "parse_json" in key_parse

    def test_pp_unused_key_is_program_scoped(self, tmp_path):
        """pp_unused 不同 program_id 应生成不同冷却 key。"""
        k1 = WeaknessCooldown.weakness_key(
            {"type": "pp_unused", "program_id": "prog_a"}
        )
        k2 = WeaknessCooldown.weakness_key(
            {"type": "pp_unused", "program_id": "prog_b"}
        )
        assert k1 != k2

    def test_plain_type_and_string_backward_compatible(self):
        """无实例字段的弱点与字符串输入保持原 key（向后兼容）。"""
        assert WeaknessCooldown.weakness_key("w1") == "w1"
        assert WeaknessCooldown.weakness_key({"type": "mentor_directive"}) == "mentor_directive"

    def test_zombie_category_cooldown_does_not_block_instance(self, tmp_path):
        """核心回归：类别桶僵尸冷却（rem>0）不得封杀同 type 的具体实例。"""
        wc = WeaknessCooldown(str(tmp_path))
        # 模拟历史遗留的类别桶冷却：tool_repeated_failure rem=5
        wc.record_result("tool_repeated_failure", effective=False, strategy="old", round_num=1)
        # 再两次让它进入冷却
        wc.record_result("tool_repeated_failure", effective=False, strategy="old", round_num=2)
        wc.record_result("tool_repeated_failure", effective=False, strategy="old", round_num=3)
        assert wc.is_cooled_down("tool_repeated_failure") is True

        # 具体工具的弱点必须放行——类别桶冷却不该一锅端
        instance = {"type": "tool_repeated_failure", "tool": "send_email", "count": 7}
        filtered = wc.filter_cooled_weaknesses([instance])
        assert len(filtered) == 1, "类别桶冷却错误地封杀了具体 tool 弱点"

    def test_same_instance_still_cools_after_repeated_failure(self, tmp_path):
        """防线不能废：同一具体实例连续失败仍需正常冷却。"""
        wc = WeaknessCooldown(str(tmp_path))
        inst = {"type": "tool_repeated_failure", "tool": "send_email"}
        # 通过 record_result 的 weakness 参数按实例记账
        for i in range(3):
            wc.record_result(
                "tool_repeated_failure", effective=False,
                strategy="retry", round_num=i, weakness=inst,
            )
        key = WeaknessCooldown.weakness_key(inst)
        assert wc.is_cooled_down(key) is True
        # 同一实例被过滤
        assert wc.filter_cooled_weaknesses([inst]) == []
        # 但另一工具不受影响
        other = {"type": "tool_repeated_failure", "tool": "parse_json"}
        assert len(wc.filter_cooled_weaknesses([other])) == 1

    def test_effective_result_uses_instance_key(self, tmp_path):
        """有效产出也按实例记账，key 对称。"""
        wc = WeaknessCooldown(str(tmp_path))
        inst = {"type": "pp_unused", "program_id": "prog_x"}
        wc.record_result("pp_unused", effective=True, round_num=1, weakness=inst)
        key = WeaknessCooldown.weakness_key(inst)
        assert wc._entries[key].total_effective == 1
        assert key not in ("pp_unused",)


class TestWallClockCooldown:
    """墙钟冷却双层保障（2026-12-17）。

    生产实证：daemon 轮时长 ~38s，COOLDOWN_ROUNDS=10 轮 ≈6.3 分钟即到期，
    pp_unused 单实例 93 连无效仍每 ~6 分钟重试。修复：冷却需同时熬过
    轮数与墙钟（取更晚到期者）。
    """

    def test_wall_clock_extends_cooldown_beyond_rounds(self, tmp_path):
        """轮数耗尽但墙钟未到 → 仍在冷却（核心回归）。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        entry = wc._entries["w1"]
        assert entry.cooldown_until_ts > time.time()  # 已设墙钟截止
        for _ in range(WeaknessCooldown.COOLDOWN_ROUNDS):
            wc.tick()
        assert entry.cooldown_remaining == 0  # 轮数已耗尽
        assert wc.is_cooled_down("w1") is True  # 墙钟仍在保护

    def test_wall_clock_expiry_ends_cooldown(self, tmp_path):
        """墙钟到期 → 冷却结束（即使轮数未耗尽）。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc.is_cooled_down("w1") is True
        wc._entries["w1"].cooldown_until_ts = time.time() - 1  # 墙钟已过
        assert wc.is_cooled_down("w1") is False

    def test_effective_clears_wall_clock(self, tmp_path):
        """生效结果同时清零墙钟截止。"""
        wc = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc.record_result("w1", effective=False, strategy="bad", round_num=i)
        assert wc.is_cooled_down("w1") is True
        wc.record_result("w1", effective=True, round_num=10)
        assert wc._entries["w1"].cooldown_until_ts == 0.0
        assert wc.is_cooled_down("w1") is False

    def test_legacy_entry_without_until_ts_uses_round_semantics(self, tmp_path):
        """旧账本条目（无 cooldown_until_ts）退回纯轮数语义。"""
        wc = WeaknessCooldown(str(tmp_path))
        legacy = CooldownEntry.from_dict({
            "weakness_type": "w1",
            "consecutive_ineffective": 9,
            "cooldown_remaining": 5,
            "last_strategy": "old",
        })
        assert legacy.cooldown_until_ts == 0.0
        wc._entries["w1"] = legacy
        assert wc.is_cooled_down("w1") is True  # remaining>0 → 冷却中
        legacy.cooldown_remaining = 0
        assert wc.is_cooled_down("w1") is False  # 轮数耗尽即结束

    def test_wall_clock_persists_across_instances(self, tmp_path):
        """墙钟截止落盘并在新实例中恢复。"""
        wc1 = WeaknessCooldown(str(tmp_path))
        for i in range(3):
            wc1.record_result("w1", effective=False, strategy="bad", round_num=i)
        wc2 = WeaknessCooldown(str(tmp_path))
        entry = wc2._entries["w1"]
        assert entry.cooldown_until_ts > time.time()
        assert wc2.is_cooled_down("w1") is True