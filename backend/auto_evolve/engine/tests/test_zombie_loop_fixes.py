# -*- coding: utf-8 -*-
"""僵尸循环修复（2026-12-17）回归测试。

背景：promote_pp_pp_169fd40b4deb 提案 18 连「验证通过却未落袋」，四层根因：
① store 中 10 个不同 spec 伪程序共享同一 program_id，修复首匹配永远命中
   priority=10.0 上限条目 → clamp 成 no-op；
② LLM 批量验证系统性丢 idx=0（弱模型返回 1-based 下标）→ 降级置信度阈值放行；
③ 冷却 10 轮 ≈ 6.3 分钟（轮时长 ~38s）即到期，永动重试。

本文件覆盖 ①②；③ 见 test_weakness_cooldown.py::TestWallClockCooldown。
"""
from __future__ import annotations

import json
import os
import sys

from auto_evolve.engine.llm_rsi import _resolve_batch_index_shift
from auto_evolve.engine.rsi_loop import (
    RSILoopController,
    _pick_pp_candidate_order,
)

# repo/auto_evolve/engine/tests/test_x.py → repo/src
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
_SRC = os.path.join(_REPO_ROOT, "src")


def _pp_dict(program_id, spec, priority=2.0, uses=0):
    """最小合法伪程序 dict（字段镜像生产 store 文件 hello.json）。"""
    return {
        "program_id": program_id,
        "spec": spec,
        "task_type": "general",
        "instructions": [],
        "preconditions": [],
        "fallback": "",
        "avoid_tools": [],
        "version": 1,
        "source_count": 1,
        "created_at": 1791602166.0,
        "updated_at": 1791602166.0,
        "uses": uses,
        "successes": 0,
        "failures": 0,
        "priority": priority,
        "repair_attempts": 0,
        "status": "active",
        "repair_history": [],
    }


class TestResolveBatchIndexShift:
    """② LLM 批量验证 1-based 下标归一判定。"""

    def test_one_based_full_set_shifts(self):
        index = {i: {"idx": i} for i in range(1, 6)}
        assert _resolve_batch_index_shift(index, 5) == 1

    def test_zero_based_no_shift(self):
        index = {i: {"idx": i} for i in range(0, 5)}
        assert _resolve_batch_index_shift(index, 5) == 0

    def test_partial_missing_idx0_no_shift(self):
        """0-based 但缺 idx=0（部分降级）不得移位——移位会错配评估。"""
        index = {i: {"idx": i} for i in range(1, 5)}  # {1,2,3,4}, chunk=5
        assert _resolve_batch_index_shift(index, 5) == 0

    def test_empty_index_no_shift(self):
        assert _resolve_batch_index_shift({}, 5) == 0

    def test_garbage_min_gt1_no_shift(self):
        index = {i: {"idx": i} for i in range(2, 7)}
        assert _resolve_batch_index_shift(index, 5) == 0

    def test_single_candidate_chunk(self):
        assert _resolve_batch_index_shift({1: {"idx": 1}}, 1) == 1
        assert _resolve_batch_index_shift({0: {"idx": 0}}, 1) == 0


class TestPickPpCandidateOrder:
    """① 伪程序优化候选排序：spec 精确匹配优先。"""

    PROG_ID = "pp_test"

    def _programs(self):
        return [
            _pp_dict(self.PROG_ID, "1+1等于几", priority=10.0),
            _pp_dict(self.PROG_ID, "say hi", priority=2.0),
            _pp_dict(self.PROG_ID, "ping", priority=2.0),
        ]

    def test_spec_match_first(self):
        order = _pick_pp_candidate_order(self._programs(), self.PROG_ID, "say hi")
        assert order[0]["spec"] == "say hi"

    def test_spec_match_case_insensitive(self):
        order = _pick_pp_candidate_order(self._programs(), self.PROG_ID, "Say Hi")
        assert order[0]["spec"] == "say hi"

    def test_no_spec_keeps_original_order(self):
        order = _pick_pp_candidate_order(self._programs(), self.PROG_ID)
        assert [p["spec"] for p in order] == ["1+1等于几", "say hi", "ping"]

    def test_spec_not_matched_falls_back_to_original_order(self):
        order = _pick_pp_candidate_order(self._programs(), self.PROG_ID, "nope")
        assert [p["spec"] for p in order] == ["1+1等于几", "say hi", "ping"]

    def test_no_match_returns_empty(self):
        assert _pick_pp_candidate_order(self._programs(), "pp_other") == []


class TestApplyPseudoProgramMultiCandidate:
    """① 真实生产方法级回归：store 同 ID 多文件时修复必须打到 spec 指向的条目。"""

    PROG_ID = "pp_169fd40b4deb"
    HINT = {"params": {"adjustments": {"priority_delta": 1.0}}}

    def _seed_store(self, tmp_path, say_hi_priority=2.0):
        gen_dir = tmp_path / "pseudo_programs" / "general"
        gen_dir.mkdir(parents=True, exist_ok=True)
        # 复刻生产布局：数字开头文件名（list_all 首匹配历史上总命中它）
        (gen_dir / "1_1__________.json").write_text(
            json.dumps(_pp_dict(self.PROG_ID, "1+1等于几", priority=10.0, uses=10),
                       ensure_ascii=False),
            encoding="utf-8",
        )
        (gen_dir / "say_hi.json").write_text(
            json.dumps(_pp_dict(self.PROG_ID, "say hi", priority=say_hi_priority),
                       ensure_ascii=False),
            encoding="utf-8",
        )
        (gen_dir / "ping.json").write_text(
            json.dumps(_pp_dict(self.PROG_ID, "ping", priority=2.0),
                       ensure_ascii=False),
            encoding="utf-8",
        )

    def _setup_store_env(self, tmp_path, monkeypatch):
        monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
        if _SRC not in sys.path:
            sys.path.insert(0, _SRC)
        from yanzhiti.agents.experience import pseudo_program as pp_mod
        # store 是模块级全局单例，必须重置才能读到本测试的临时根目录
        monkeypatch.setattr(pp_mod, "_store", None)

    def _read_priority(self, tmp_path, name):
        p = tmp_path / "pseudo_programs" / "general" / name
        return json.loads(p.read_text(encoding="utf-8"))["priority"]

    def test_spec_matched_entry_gets_bumped(self, tmp_path, monkeypatch):
        self._seed_store(tmp_path)
        self._setup_store_env(tmp_path, monkeypatch)
        data_dir = tmp_path / "engine_data"
        data_dir.mkdir()
        loop = RSILoopController(data_dir=str(data_dir))
        ok = loop._apply_pseudo_program_optimization(
            self.PROG_ID, self.HINT, spec="say hi"
        )
        assert ok is True, "spec 匹配条目 priority=2.0，+1.0 必须产生实质变更"
        assert self._read_priority(tmp_path, "say_hi.json") == 3.0
        assert self._read_priority(tmp_path, "1_1__________.json") == 10.0, \
            "满级条目不得被误改"

    def test_fallthrough_when_spec_matched_at_cap(self, tmp_path, monkeypatch):
        """spec 匹配条目已到 clamp 上限 → 继续遍历其余同 ID 条目。"""
        self._seed_store(tmp_path, say_hi_priority=10.0)
        self._setup_store_env(tmp_path, monkeypatch)
        data_dir = tmp_path / "engine_data"
        data_dir.mkdir()
        loop = RSILoopController(data_dir=str(data_dir))
        ok = loop._apply_pseudo_program_optimization(
            self.PROG_ID, self.HINT, spec="say hi"
        )
        assert ok is True, "首匹配 no-op 后必须继续尝试，直到产出实质变更"
        assert self._read_priority(tmp_path, "ping.json") == 3.0

    def test_all_candidates_at_cap_is_noop_reject(self, tmp_path, monkeypatch):
        """全部候选均满级 → 保持 no-op 拒绝语义（不虚报采纳）。"""
        gen_dir = tmp_path / "pseudo_programs" / "general"
        gen_dir.mkdir(parents=True)
        (gen_dir / "a.json").write_text(
            json.dumps(_pp_dict(self.PROG_ID, "a", priority=10.0), ensure_ascii=False),
            encoding="utf-8",
        )
        (gen_dir / "b.json").write_text(
            json.dumps(_pp_dict(self.PROG_ID, "b", priority=10.0), ensure_ascii=False),
            encoding="utf-8",
        )
        self._setup_store_env(tmp_path, monkeypatch)
        data_dir = tmp_path / "engine_data"
        data_dir.mkdir()
        loop = RSILoopController(data_dir=str(data_dir))
        ok = loop._apply_pseudo_program_optimization(
            self.PROG_ID, self.HINT, spec="a"
        )
        assert ok is False

    def test_unknown_program_id_rejected(self, tmp_path, monkeypatch):
        gen_dir = tmp_path / "pseudo_programs" / "general"
        gen_dir.mkdir(parents=True)
        self._setup_store_env(tmp_path, monkeypatch)
        data_dir = tmp_path / "engine_data"
        data_dir.mkdir()
        loop = RSILoopController(data_dir=str(data_dir))
        ok = loop._apply_pseudo_program_optimization("pp_nonexistent", self.HINT)
        assert ok is False
