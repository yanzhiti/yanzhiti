# -*- coding: utf-8 -*-
"""守护护栏测试：记忆护栏（_MemoryGuard）+ 无效标记防复发（expire_stale_ineffective）。

两个护栏都针对 2026-10-08 实测的真实事故：
- 记忆护栏：守护 agent 曾改写跨项目/项目级 MEMORY.md（scope leak），把人工整合规则拆碎重写。
- 防 starvation：缺陷期假阴性 ineffective 条目曾永久禁锢核心模块（62 条→守护 11 轮 0 采纳）。

测试覆盖边界与保守性，并配套变异验证脚本 mutate_guardrails.py。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

# 让测试可定位项目根（auto_evolve 在仓库内）
ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from auto_evolve.engine.evo_state import EvolutionStateStore  # noqa: E402
from auto_evolve.engine.rsi_daemon import _MemoryGuard  # noqa: E402


# ---------------------------------------------------------------------------
# _MemoryGuard
# ---------------------------------------------------------------------------

class TestMemoryGuard:
    def test_reverts_changed_file(self, tmp_path):
        f = tmp_path / "MEMORY.md"
        f.write_text("ORIGINAL", encoding="utf-8")
        g = _MemoryGuard()
        # 用测试文件覆盖快照，避免触碰真实记忆文件
        g._snapshots = {f: b"ORIGINAL"}
        f.write_text("HACKED BY DAEMON", encoding="utf-8")
        reverted = g.enforce()
        assert str(f) in reverted
        assert f.read_text(encoding="utf-8") == "ORIGINAL"

    def test_no_revert_when_unchanged(self, tmp_path):
        f = tmp_path / "MEMORY.md"
        f.write_text("ORIGINAL", encoding="utf-8")
        g = _MemoryGuard()
        g._snapshots = {f: f.read_bytes()}
        reverted = g.enforce()
        assert reverted == []

    def test_reverts_deleted_file(self, tmp_path):
        f = tmp_path / "MEMORY.md"
        f.write_text("ORIGINAL", encoding="utf-8")
        g = _MemoryGuard()
        g._snapshots = {f: b"ORIGINAL"}
        f.unlink()
        reverted = g.enforce()
        assert str(f) in reverted
        # 从快照重建
        assert f.read_text(encoding="utf-8") == "ORIGINAL"

    def test_multiple_files_one_changed(self, tmp_path):
        f1 = tmp_path / "MEMORY.md"
        f2 = tmp_path / "user-X" / "MEMORY.md"
        f2.parent.mkdir(parents=True)
        f1.write_text("A", encoding="utf-8")
        f2.write_text("B", encoding="utf-8")
        g = _MemoryGuard()
        g._snapshots = {f1: b"A", f2: b"B"}
        f2.write_text("B-HACKED", encoding="utf-8")
        reverted = g.enforce()
        assert str(f2) in reverted
        assert str(f1) not in reverted
        assert f1.read_text(encoding="utf-8") == "A"
        assert f2.read_text(encoding="utf-8") == "B"


# ---------------------------------------------------------------------------
# expire_stale_ineffective
# ---------------------------------------------------------------------------

def _mark_ineffective(store: EvolutionStateStore, action_id: str, rounds: int = 5):
    """通过连续触发失败把动作标记为 ineffective。"""
    for r in range(1, rounds + 1):
        store.trigger(
            action_id, effective=False, round_no=r,
            channel=f"err{r}", failure_type="boom",
        )


class TestExpireStaleIneffective:
    def test_reactivates_beyond_window(self, tmp_path):
        store = EvolutionStateStore(data_dir=str(tmp_path))
        aid = store.record_applied(
            "modify_source_diff", "parse_json", {"x": 1}, applied_round=10,
        )
        _mark_ineffective(store, aid, rounds=5)
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "ineffective"
        assert evo.ineffective_since_round == 5

        # 边界内（155 - 5 = 150，不 > 150）：不激活
        assert store.expire_stale_ineffective(current_round=155, max_age_rounds=150) == 0
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "ineffective"

        # 越过窗口（156 - 5 = 151 > 150）：激活
        n = store.expire_stale_ineffective(current_round=156, max_age_rounds=150)
        assert n == 1
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "active"
        # 重新进入可提议集合的外部表现：不再出现在 ineffective_targets
        assert ("modify_source_diff", "parse_json") not in store.ineffective_targets()

    def test_unknown_round_not_expired(self, tmp_path):
        store = EvolutionStateStore(data_dir=str(tmp_path))
        aid = store.record_applied(
            "modify_source_diff", "send_email", {"y": 2}, applied_round=1,
        )
        # 用 round_no=None 触发：标记 ineffective 但 ineffective_since_round=0（未知轮次）
        for r in range(1, 6):
            store.trigger(aid, effective=False, round_no=None, channel=f"e{r}")
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "ineffective"
        assert evo.ineffective_since_round == 0
        # 保守：未知轮次的存量数据不自动过期
        assert store.expire_stale_ineffective(current_round=9999, max_age_rounds=150) == 0
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "ineffective"

    def test_max_age_non_positive_returns_zero(self, tmp_path):
        store = EvolutionStateStore(data_dir=str(tmp_path))
        aid = store.record_applied("add_retry_rule", "fetch_webpage", {}, applied_round=3)
        _mark_ineffective(store, aid, rounds=5)
        assert store.expire_stale_ineffective(current_round=9999, max_age_rounds=0) == 0
        assert store.expire_stale_ineffective(current_round=9999, max_age_rounds=-5) == 0

    def test_active_entries_untouched(self, tmp_path):
        store = EvolutionStateStore(data_dir=str(tmp_path))
        aid = store.record_applied("improve_own_code", "config_audit", {}, applied_round=2)
        # 只触发 1 次成功：保持 active
        store.trigger(aid, effective=True, round_no=1, channel="ok")
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "active"
        assert store.expire_stale_ineffective(current_round=9999, max_age_rounds=150) == 0
        evo = next(e for e in store.all() if e.action_id == aid)
        assert evo.status == "active"
