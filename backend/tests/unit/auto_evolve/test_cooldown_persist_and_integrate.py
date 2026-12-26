"""V11: 目标冷却持久化 + 进化循环集成测试。

B6世界模型识别的V10两个P0缺陷:
1. 冷却状态仅存内存(self._cooldowns)——进程重启后冷却失效
2. is_target_cooling从未被进化循环调用——冷却机制是死代码

本测试覆盖:
- set_cooldown 写盘持久化
- 重启后冷却状态恢复
- 过期冷却加载时清理
- _prefilter_proposals 集成冷却检查
"""
import json
import os
import time
from unittest.mock import MagicMock, patch

import pytest

from auto_evolve.engine.evo_state import EvolutionStateStore


# ─── 冷却持久化测试 ────────────────────────────────────────────


class TestCooldownPersistence:
    """冷却状态持久化到磁盘。"""

    def test_set_cooldown_persists_to_disk(self, tmp_path):
        """set_cooldown 应将冷却状态写入 cooldowns.json。"""
        store = EvolutionStateStore(str(tmp_path))
        store.set_cooldown("some/target.py", 300)
        cooldown_file = os.path.join(str(tmp_path), "cooldowns.json")
        assert os.path.exists(cooldown_file), "cooldowns.json 应存在"
        with open(cooldown_file, encoding="utf-8") as f:
            data = json.load(f)
        assert "some/target.py" in data, "冷却目标应写入文件"

    def test_cooldown_survives_restart(self, tmp_path):
        """重启后新实例应恢复冷却状态。"""
        store1 = EvolutionStateStore(str(tmp_path))
        store1.set_cooldown("some/target.py", 300)
        # 模拟重启: 创建新实例
        store2 = EvolutionStateStore(str(tmp_path))
        assert store2.is_target_cooling("some/target.py"), "重启后冷却应仍有效"

    def test_expired_cooldown_cleaned_on_load(self, tmp_path):
        """加载时过期的冷却应被清理(不阻塞)。"""
        # 手动写入一个已过期的冷却
        cooldown_file = os.path.join(str(tmp_path), "cooldowns.json")
        expired = time.time() - 100  # 100秒前过期
        with open(cooldown_file, "w", encoding="utf-8") as f:
            json.dump({"old/target.py": expired}, f)
        store = EvolutionStateStore(str(tmp_path))
        assert not store.is_target_cooling("old/target.py"), "过期冷却不应阻塞"

    def test_cooldown_not_cooling_after_expiry(self, tmp_path):
        """冷却到期后 is_target_cooling 返回 False。"""
        store = EvolutionStateStore(str(tmp_path))
        store.set_cooldown("some/target.py", 0.1)  # 0.1秒冷却
        assert store.is_target_cooling("some/target.py")
        time.sleep(0.15)
        assert not store.is_target_cooling("some/target.py"), "到期后不应冷却"

    def test_no_cooldown_file_no_error(self, tmp_path):
        """无 cooldowns.json 时正常启动(向后兼容)。"""
        store = EvolutionStateStore(str(tmp_path))
        assert not store.is_target_cooling("any/target.py")


# ─── 进化循环集成测试 ──────────────────────────────────────────


class TestPrefilterCooldownIntegration:
    """_prefilter_proposals 应集成 is_target_cooling 检查。"""

    def _make_loop(self, tmp_path, cooling_targets=None):
        """构造最小 RSILoop 实例用于测试 _prefilter_proposals。"""
        from auto_evolve.engine.rsi_loop import RSILoopController

        evo_state = EvolutionStateStore(str(tmp_path))
        for tgt in (cooling_targets or []):
            evo_state.set_cooldown(tgt, 300)

        loop = RSILoopController.__new__(RSILoopController)
        loop._evo_state = evo_state
        loop._adapter = MagicMock()
        return loop

    def test_prefilter_skips_cooling_target(self, tmp_path):
        """冷却中的目标提案应被预筛跳过。"""
        loop = self._make_loop(tmp_path, cooling_targets=["cooling/target.py"])
        proposals = [
            {"target": "cooling/target.py", "confidence": 0.8},
            {"target": "normal/target.py", "confidence": 0.8},
        ]
        kept, skipped = loop._prefilter_proposals(proposals)
        skipped_targets = [p["target"] for p in skipped]
        kept_targets = [p["target"] for p in kept]
        assert "cooling/target.py" in skipped_targets, "冷却目标应被跳过"
        assert "normal/target.py" in kept_targets, "正常目标应保留"

    def test_prefilter_cooldown_reason(self, tmp_path):
        """被冷却跳过的提案应标记 prefilter_reason。"""
        loop = self._make_loop(tmp_path, cooling_targets=["cooling/target.py"])
        proposals = [{"target": "cooling/target.py", "confidence": 0.8}]
        kept, skipped = loop._prefilter_proposals(proposals)
        assert len(skipped) == 1
        assert "cool" in skipped[0].get("prefilter_reason", "").lower()

    def test_prefilter_no_cooldown_all_kept(self, tmp_path):
        """无冷却时所有提案正常通过。"""
        loop = self._make_loop(tmp_path)
        proposals = [
            {"target": "a/target.py", "confidence": 0.8},
            {"target": "b/target.py", "confidence": 0.8},
        ]
        kept, skipped = loop._prefilter_proposals(proposals)
        assert len(kept) == 2
        assert len(skipped) == 0

    def test_prefilter_cooldown_beats_unresolved(self, tmp_path):
        """冷却优先于欠债：刚失败的目标(冷却中)即使unresolved也应跳过。

        V11原设计"欠债优先于冷却"导致无限循环——daemon对evo_state.py
        反复提议→失败→回滚→设冷却→但unresolved绕过冷却→再提议。
        修复：冷却检查移到unresolved之前，冷却期内一律跳过，
        冷却到期后unresolved目标恢复高优先级。
        """
        loop = self._make_loop(tmp_path, cooling_targets=["unresolved/target.py"])
        # 模拟一条 ineffective 记录
        from auto_evolve.engine.evo_state import AppliedEvolution

        evo = AppliedEvolution(
            action_id="test-1",
            action_type="improve",
            target="unresolved/target.py",
            params={},
            reason="test",
            applied_round=1,
            status="ineffective",
        )
        loop._evo_state._applied.append(evo)

        proposals = [{"target": "unresolved/target.py", "confidence": 0.5}]
        kept, skipped = loop._prefilter_proposals(proposals)
        # 冷却中的目标应被跳过（即使unresolved）
        assert len(skipped) == 1, "冷却中的unresolved目标应被跳过"
        assert "cool" in skipped[0].get("prefilter_reason", "").lower()

    def test_prefilter_unresolved_kept_after_cooldown_expires(self, tmp_path):
        """冷却到期后unresolved目标恢复高优先级保留。"""
        loop = self._make_loop(tmp_path)
        from auto_evolve.engine.evo_state import AppliedEvolution

        evo = AppliedEvolution(
            action_id="test-2",
            action_type="improve",
            target="debt/target.py",
            params={},
            reason="test",
            applied_round=1,
            status="ineffective",
        )
        loop._evo_state._applied.append(evo)
        # 不设冷却（或冷却已过期）
        proposals = [{"target": "debt/target.py", "confidence": 0.5}]
        kept, skipped = loop._prefilter_proposals(proposals)
        assert len(kept) == 1, "冷却到期后欠债目标应保留"
        assert kept[0].get("known_unresolved") is True