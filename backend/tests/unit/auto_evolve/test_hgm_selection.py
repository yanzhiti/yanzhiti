# -*- coding: utf-8 -*-
"""HGM 选择策略（CMP + Thompson 采样）单元测试。

依据 Huxley-Gödel Machine (arXiv:2510.21614)：
- 谱系元生产力 CMP(a) = 子树聚合成功 / (成功+失败)
- Thompson 采样 + τ 退火选扩展节点，取代均匀随机/只看当前分
- 元生产力-性能错配（MPM）：未采纳节点也可能孕育高产谱系

同时覆盖 _load_index 的 children_ids 重建（2026-12-03 修复：
record() 只改内存父节点，重载后谱系全部断裂成叶子）。

变异对照（非真空绿）：
- 注释掉 _load_index 的重建循环 → clade_counts 退化为单节点 → 测试变红。
"""
from __future__ import annotations

import random

import pytest

from auto_evolve.engine.archive import ArchiveEntry, EvolutionArchive
from auto_evolve.engine.weakness_cooldown import WeaknessCooldown


@pytest.fixture
def tmp_archive(tmp_path):
    return EvolutionArchive(str(tmp_path))


def _entry(entry_id: str, adopted: bool, parent_id: str = "",
           status: str = "active", round_num: int = 1) -> ArchiveEntry:
    return ArchiveEntry(
        entry_id=entry_id,
        round=round_num,
        weakness={"type": "t"},
        proposal={"name": "p", "target": "x", "remedy": "r"},
        validation_result={},
        adopted=adopted,
        parent_id=parent_id,
        status=status,
    )


class TestCladeCounts:
    """CMP 谱系聚合的正确性（合成树，确定性断言）。"""

    def test_leaf_node_counts_self(self, tmp_archive):
        tmp_archive.record(_entry("a1", adopted=True))
        n_s, n_f, size = tmp_archive.clade_counts("a1")
        assert (n_s, n_f, size) == (1, 0, 1)

    def test_clade_aggregates_descendants(self, tmp_archive):
        # a(adopted) -> b(failed) -> c(adopted), d(failed)
        tmp_archive.record(_entry("a", adopted=True))
        tmp_archive.record(_entry("b", adopted=False, parent_id="a"))
        tmp_archive.record(_entry("c", adopted=True, parent_id="b"))
        tmp_archive.record(_entry("d", adopted=False, parent_id="b"))
        n_s, n_f, size = tmp_archive.clade_counts("a")
        assert (n_s, n_f, size) == (2, 2, 4)
        # b 的谱系不含 a；b(fail)+c(success)+d(fail)
        n_s, n_f, size = tmp_archive.clade_counts("b")
        assert (n_s, n_f, size) == (1, 2, 3)

    def test_rolled_back_counts_as_failure(self, tmp_archive):
        # 采纳后被回滚 = 最终无产出（HGM 语义）
        tmp_archive.record(_entry("a", adopted=True, status="rolled_back"))
        assert tmp_archive._node_outcome(
            tmp_archive.get("a")) == 0

    def test_cmp_medium_ancestor_beats_uniform_greedy(self, tmp_archive):
        """MPM 场景：未采纳的祖先 a 有高产后代 → CMP 不为 0。"""
        tmp_archive.record(_entry("a", adopted=False))
        tmp_archive.record(_entry("a1", adopted=True, parent_id="a"))
        tmp_archive.record(_entry("a2", adopted=True, parent_id="a"))
        assert tmp_archive.clade_metaproductivity("a") == pytest.approx(2 / 3)

    def test_cycle_safe(self, tmp_archive):
        tmp_archive.record(_entry("x", adopted=True, parent_id="y"))
        tmp_archive.record(_entry("y", adopted=True, parent_id="x"))
        # 环状引用不死循环、不重复计数
        n_s, n_f, size = tmp_archive.clade_counts("x")
        assert size == 2 and n_s == 2


class TestLoadIndexChildrenRebuild:
    """重载后 children_ids 必须从 parent_id 重建（真实数据曾 3181 条断链）。"""

    def test_children_rebuilt_after_reload(self, tmp_path):
        arch = EvolutionArchive(str(tmp_path))
        arch.record(_entry("p", adopted=True))
        arch.record(_entry("c1", adopted=True, parent_id="p"))
        arch.record(_entry("c2", adopted=False, parent_id="p"))
        # 新实例从磁盘重载
        arch2 = EvolutionArchive(str(tmp_path))
        assert arch2.get("p").get("children_ids") == ["c1", "c2"]
        n_s, n_f, size = arch2.clade_counts("p")
        assert (n_s, n_f, size) == (2, 1, 3)


class TestSampleVariantHgm:
    """HGM 扩展采样：高 CMP 谱系收敛 + 早期探索。"""

    def _build_tree(self, arch):
        # 高产谱系 H：根(未采纳!) + 8 个采纳后代 —— MPM 错配节点
        arch.record(_entry("h", adopted=False, round_num=1))
        for i in range(8):
            arch.record(_entry(f"h{i}", adopted=True, parent_id="h",
                               round_num=2))
        # 低产谱系 L：根(采纳) + 8 个失败后代 —— 单节点看是"好"节点
        arch.record(_entry("l", adopted=True, round_num=1))
        for i in range(8):
            arch.record(_entry(f"l{i}", adopted=False, parent_id="l",
                               round_num=2))

    def test_late_round_converges_to_productive_clade(self, tmp_archive):
        self._build_tree(tmp_archive)
        random.seed(42)
        picks = [tmp_archive.sample_variant_hgm(round_num=5000)["entry_id"]
                 for _ in range(300)]
        h_ratio = sum(1 for p in picks if p == "h" or p.startswith("h")) / len(picks)
        # τ=12.5 时高产谱系应压倒性胜出（均匀随机只有 50%）
        assert h_ratio > 0.7, f"高产谱系采样占比过低: {h_ratio}"

    def test_early_round_explores(self, tmp_archive):
        self._build_tree(tmp_archive)
        random.seed(7)
        picks = {tmp_archive.sample_variant_hgm(round_num=1)["entry_id"]
                 for _ in range(400)}
        # τ=1 早期：两侧谱系都应被充分探索
        assert any(p == "h" or p.startswith("h") for p in picks)
        assert any(p == "l" or p.startswith("l") for p in picks)

    def test_empty_archive_returns_none(self, tmp_archive):
        assert tmp_archive.sample_variant_hgm(round_num=1) is None

    def test_rolled_back_never_selected(self, tmp_archive):
        tmp_archive.record(_entry("dead", adopted=True, status="rolled_back"))
        tmp_archive.record(_entry("ok", adopted=True))
        random.seed(1)
        for _ in range(50):
            assert tmp_archive.sample_variant_hgm(round_num=100)["entry_id"] == "ok"


class TestWeaknessCmpRanking:
    """弱点类型级 CMP Thompson 重排。"""

    def test_totals_accumulate_and_persist(self, tmp_path):
        wc = WeaknessCooldown(str(tmp_path))
        wc.record_result("t_good", effective=True, round_num=1)
        wc.record_result("t_good", effective=True, round_num=2)
        wc.record_result("t_good", effective=False, round_num=3)
        assert wc.type_cmp("t_good") == pytest.approx(2 / 3)
        # 持久化后重载，累计计数不丢（区别于连续计数清零逻辑）
        wc2 = WeaknessCooldown(str(tmp_path))
        assert wc2.type_cmp("t_good") == pytest.approx(2 / 3)

    def test_no_history_is_neutral_prior(self, tmp_path):
        wc = WeaknessCooldown(str(tmp_path))
        assert wc.type_cmp("never_seen") == 0.5

    def test_rank_keeps_all_and_pins_mentor(self, tmp_path):
        wc = WeaknessCooldown(str(tmp_path))
        # t_bad 历史 1 成 9 败；t_good 9 成 1 败
        for _ in range(9):
            wc.record_result("t_bad", effective=False, round_num=1)
        wc.record_result("t_bad", effective=True, round_num=1)
        for _ in range(9):
            wc.record_result("t_good", effective=True, round_num=1)
        wc.record_result("t_good", effective=False, round_num=1)
        weaknesses = [
            {"type": "t_bad", "severity": 0.9},
            {"type": "t_good", "severity": 0.5},
            {"type": "mentor_directive", "severity": 1.0},
            {"type": "t_fresh", "severity": 0.4},
        ]
        random.seed(0)
        ranked = wc.rank_by_cmp(weaknesses, round_num=5000)
        # 不丢弃：4 条全部保留
        assert len(ranked) == 4
        assert {w["type"] for w in ranked} == {
            "t_bad", "t_good", "mentor_directive", "t_fresh"}
        # 导师指令恒钉顶
        assert ranked[0]["type"] == "mentor_directive"
        # 高 CMP 类型在低 CMP 类型之前（后 3 条内）
        order = [w["type"] for w in ranked[1:]]
        assert order.index("t_good") < order.index("t_bad")

    def test_single_weakness_no_op(self, tmp_path):
        wc = WeaknessCooldown(str(tmp_path))
        ws = [{"type": "only", "severity": 0.5}]
        assert wc.rank_by_cmp(ws, round_num=1) == ws
