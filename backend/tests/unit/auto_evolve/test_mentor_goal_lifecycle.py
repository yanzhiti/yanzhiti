# -*- coding: utf-8 -*-
"""导师目标生命周期管理测试——完成检测 + 过期清除。

背景缺陷（2026-11-14 发现）：mentor_goal.json 一旦写入就永不更新，
即使目标函数早已从"空壳"变为有真实逻辑，守护进程重启后仍重读同一
目标、每轮重复修改同一函数（_refresh_oauth2_token 被改 6+ 次，
5 个 applied commit）。根因：导师目标无完成检测/清除机制。

修复覆盖：
1. 交付检测：导师目标指向的 target 文件被成功修改 → 清除目标（内存+磁盘）
2. 过期清除：目标活跃超过 MAX_ROUNDS 轮仍未完成 → 自动过期
3. 磁盘同步：清除时更新 mentor_goal.json 标记 completed，防重启后重注入
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# 确保仓库根目录在 sys.path
_REPO = Path(__file__).resolve().parents[3]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from auto_evolve.engine.rsi_loop import RSILoopController


@pytest.fixture(autouse=True)
def _isolate_data_dir(tmp_path):
    """隔离数据目录——防止测试中 _clear_mentor_goal 写入生产 mentor_goal.json。

    _clear_mentor_goal 内部调用 engine_config().data_dir 定位磁盘文件，
    若不隔离，触发交付清除的测试会覆盖真实 data/mentor_goal.json。
    """
    with patch("auto_evolve.engine.rsi_loop.engine_config") as mock_cfg:
        mock_cfg.return_value.data_dir = str(tmp_path)
        yield


def _make_bare_loop() -> RSILoopController:
    """创建跳过 __init__ 的轻量 RSILoopController，仅设置必要属性。"""
    loop = object.__new__(RSILoopController)
    loop._mentor_goal = ""
    loop._adapter = None
    loop._mentor_goal_rounds = 0
    loop._mentor_goal_last_round = -1
    return loop


class TestMentorGoalDeliveryDetection:
    """导师目标交付检测测试。"""

    def test_goal_cleared_when_target_file_modified(self):
        """目标指向 discovery_loop.py 且该文件被成功修改 → 目标应清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal(
            "改进 discovery_loop.py 的 _refresh_oauth2_token 函数（约765行）：当前是空壳实现"
        )
        actions = [
            {"action": "improve_own_code",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "已注入改进: 增加config None检查"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal == "", "目标文件已成功修改，导师目标应被清除"

    def test_goal_not_cleared_when_different_target(self):
        """动作修改的是其他文件 → 导师目标不应清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        actions = [
            {"action": "improve_own_code",
             "target": "auto_evolve/engine/agent_dev.py",
             "result": "已注入改进"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != "", "修改的是不同文件，导师目标不应清除"

    def test_goal_not_cleared_when_action_failed(self):
        """动作 target 匹配但执行失败 → 导师目标不应清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        actions = [
            {"action": "improve_own_code",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "执行失败: FileNotFoundError"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != "", "动作执行失败，导师目标不应清除"

    def test_goal_not_cleared_when_result_contains_error(self):
        """动作 result 含 error（小写）→ 视为失败，目标不清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        actions = [
            {"action": "modify_source_diff",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "error: old_text not found"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != ""

    def test_goal_not_cleared_when_result_contains_rejected(self):
        """动作 result 含'被拒绝'（API回归保护拒绝）→ 视为失败，目标不清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        actions = [
            {"action": "modify_source_diff",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "源码进化被拒绝(API 回归保护): from_dict 丢失"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != "", "被拒绝的修改不应视为已交付"

    def test_goal_not_cleared_when_result_contains_intercepted(self):
        """动作 result 含'拦截'（门禁拦截）→ 视为失败，目标不清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        actions = [
            {"action": "modify_source_diff",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "门3.9拦截: shadowed method detected"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != "", "被拦截的修改不应视为已交付"

    def test_rsi_self_goal_cleared_on_source_modification(self):
        """目标无具体文件（rsi_self）且源码修改动作成功 → 目标清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("提升RSI自身的代码质量扫描能力")
        actions = [
            {"action": "improve_own_code",
             "target": "rsi_self",
             "result": "已注入改进"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal == "", "rsi_self 目标下源码修改成功，目标应清除"

    def test_rsi_self_goal_not_cleared_on_non_source_action(self):
        """目标无具体文件但动作是配置变更（非源码修改）→ 目标不清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("提升RSI自身的代码质量扫描能力")
        actions = [
            {"action": "update_config",
             "target": "rsi_self",
             "result": "配置已更新"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert loop._mentor_goal != "", "非源码修改动作不应清除导师目标"

    def test_no_goal_noop(self):
        """无导师目标时调用不应崩溃。"""
        loop = _make_bare_loop()
        actions = [{"action": "improve_own_code", "target": "x.py", "result": "ok"}]
        loop._check_mentor_goal_delivered(actions, round_num=1)  # 不应抛异常
        assert loop._mentor_goal == ""

    def test_empty_actions_noop(self):
        """动作列表为空时不应清除目标。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        loop._check_mentor_goal_delivered([], round_num=1)
        assert loop._mentor_goal != ""


class TestMentorGoalStalenessExpiration:
    """导师目标过期清除测试。"""

    def test_goal_expired_after_max_rounds(self):
        """目标活跃超过 MAX_ROUNDS 轮 → 自动过期清除。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        max_rounds = RSILoopController._MENTOR_GOAL_MAX_ROUNDS
        # 模拟前 max_rounds 轮均无成功修改（不同 target / 空动作）
        for r in range(1, max_rounds + 1):
            loop._check_mentor_goal_delivered(
                [{"action": "improve_own_code",
                  "target": "auto_evolve/engine/other.py",
                  "result": "ok"}],
                round_num=r,
            )
            if r < max_rounds:
                assert loop._mentor_goal != "", f"第{r}轮不应过期"
        # 第 max_rounds 轮后应已过期
        assert loop._mentor_goal == "", f"超过{max_rounds}轮未交付，目标应过期"

    def test_round_counter_resets_on_new_goal(self):
        """set_mentor_goal 重置轮次计数器。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("目标A")
        for r in range(1, 4):
            loop._check_mentor_goal_delivered([], round_num=r)
        assert loop._mentor_goal_rounds == 3
        loop.set_mentor_goal("目标B")
        assert loop._mentor_goal_rounds == 0, "新目标应重置轮次计数"

    def test_same_round_not_double_counted(self):
        """同一轮内多次调用（多提案）只计一次。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        for _ in range(3):  # 同一轮 3 个提案
            loop._check_mentor_goal_delivered([], round_num=1)
        assert loop._mentor_goal_rounds == 1, "同一轮只应计数一次"


class TestMentorGoalDiskSync:
    """导师目标磁盘同步测试。"""

    def test_disk_file_marked_completed(self, tmp_path):
        """交付后 mentor_goal.json 应标记 completed=True、goal=''。"""
        loop = _make_bare_loop()
        # 准备磁盘文件
        mg_path = tmp_path / "mentor_goal.json"
        mg_path.write_text(json.dumps({
            "goal": "改进 discovery_loop.py 的 _refresh_oauth2_token 函数",
        }, ensure_ascii=False), encoding="utf-8")
        loop.set_mentor_goal("改进 discovery_loop.py 的 _refresh_oauth2_token 函数")
        actions = [
            {"action": "improve_own_code",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "已注入改进"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        # 验证磁盘文件
        data = json.loads(mg_path.read_text(encoding="utf-8"))
        assert data.get("completed") is True, "磁盘应标记 completed=True"
        assert data.get("goal") == "", "磁盘 goal 应清空"
        assert "completed_at" in data, "应记录完成时间"
        assert "completed_goal" in data, "应保留原目标文本备查"

    def test_adapter_goal_cleared(self):
        """交付后 adapter.mentor_goal 也应同步清除。"""
        loop = _make_bare_loop()
        adapter = MagicMock()
        adapter.mentor_goal = ""
        loop._adapter = adapter
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        assert adapter.mentor_goal != ""
        actions = [
            {"action": "improve_own_code",
             "target": "auto_evolve/engine/discovery_loop.py",
             "result": "已注入改进"},
        ]
        loop._check_mentor_goal_delivered(actions, round_num=1)
        assert adapter.mentor_goal == "", "adapter.mentor_goal 应同步清除"

    def test_disk_write_failure_does_not_crash(self, tmp_path):
        """磁盘写入失败不应影响内存清除（降级容错）。"""
        loop = _make_bare_loop()
        loop.set_mentor_goal("改进 discovery_loop.py 的某函数")
        with patch("auto_evolve.engine.rsi_loop.engine_config") as mock_cfg:
            mock_cfg.return_value.data_dir = str(tmp_path / "nonexistent_deep" / "dir")
            actions = [
                {"action": "improve_own_code",
                 "target": "auto_evolve/engine/discovery_loop.py",
                 "result": "已注入改进"},
            ]
            loop._check_mentor_goal_delivered(actions, round_num=1)  # 不应抛异常
        assert loop._mentor_goal == "", "磁盘写入失败不影响内存清除"