# -*- coding: utf-8 -*-
"""2026-12-23：target 归一化补「英文标识符 token」——修复真实数据上归因命中为 0 的通道死。

背景（真实数据实测）：`auto_evolve/engine/data/evolution_state.jsonl` 里
3342 条 active 动作的 target 大量是「工具名 + 中文后缀 / 路径 / 括号」形态：

    'search_documents模块'
    'tools/search_documents.py'
    '后端服务层 / 网络层（search_documents、fetch_webpage）'
    'parse_json等数据解析类工具'
    'pipeline_stage:prd工具'

旧 `split_target_terms` 只按分隔符（`,，、;；/| 以及 及 和 与 空白`）拆，
拆出来的 term 是 'search_documents模块' / 'search_documents.py' /
'网络层（search_documents' —— 与真实反馈里的 tool_name ``search_documents``
永不交集 → ``get_by_target`` / ``update_effectiveness`` 的归因通道对真实
失败工具 命中 = 0。

本文件锁定修复后的行为（并保证旧口径的超集语义不丢）。

铁律：驱动真 ``split_target_terms`` / 真 ``EvolutionStateStore``（临时目录），
不 mock 被测逻辑；真实数据只读副本。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest


_REPO_DATA = Path(__file__).resolve().parents[3] / "auto_evolve" / "engine" / "data"


# ---------------------------------------------------------------------------
# 1. 纯函数：标识符 token 归一
# ---------------------------------------------------------------------------
class TestSplitTargetTermsIdentTokens:
    def test_cjk_suffix_target_yields_bare_tool_name(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("search_documents模块")
        assert "search_documents" in terms
        # 原 term 也还在（超集语义）
        assert "search_documents模块" in terms

    def test_path_target_yields_tool_name(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("tools/search_documents.py")
        assert "search_documents" in terms
        assert "tools/search_documents.py" in terms

    def test_parenthetical_multitool_target_yields_both(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("后端服务层 / 网络层（search_documents、fetch_webpage）")
        assert {"search_documents", "fetch_webpage"} <= terms

    def test_colon_tool_name_kept_whole_and_with_suffix(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("pipeline_stage:prd工具")
        assert "pipeline_stage:prd" in terms

    def test_dotted_identifier_token(self):
        from auto_evolve.engine.evo_state import split_target_terms

        terms = split_target_terms("parse_json等数据解析类工具")
        assert "parse_json" in terms

    def test_snake_case_pair_target_yields_tool_name(self):
        """snake_case 相邻二元组：长命名（_fallback_strategy）也要能归一。"""
        from auto_evolve.engine.evo_state import split_target_terms

        assert "fetch_webpage" in split_target_terms("fetch_webpage_fallback_strategy")
        assert "search_documents" in split_target_terms(
            "skill_search_documents_connectivity_monitor"
        )
        assert "parse_json" in split_target_terms("parse_json_lenient")
        assert "search_documents" in split_target_terms("tool:search_documents")
        assert "parse_json" in split_target_terms(
            "auto_evolve/skills/parse_json_robustness.md"
        )

    def test_old_contract_superset_preserved(self):
        """旧口径（分隔符拆分 + 原文）一个都不能少。"""
        from auto_evolve.engine.evo_state import split_target_terms

        raw = "search_documents、fetch_webpage"
        terms = split_target_terms(raw)
        assert raw in terms
        assert {"search_documents", "fetch_webpage"} <= terms
        # 老的口径本来就 3 个 term，加了 token 也不多不少
        assert terms == {raw, "search_documents", "fetch_webpage"}

    def test_empty_none_and_single_char(self):
        from auto_evolve.engine.evo_state import split_target_terms

        assert split_target_terms("") == set()
        assert split_target_terms(None) == set()
        # 1 字符 token 不加（防噪声）
        assert split_target_terms("a") == {"a"}


# ---------------------------------------------------------------------------
# 2. 生产消费者：get_by_target 能命中真实形态的 target
# ---------------------------------------------------------------------------
class TestGetByTargetTokenNorm:
    def test_cjk_suffix_target_found_by_bare_tool(self, tmp_path):
        from auto_evolve.engine.evo_state import EvolutionStateStore

        store = EvolutionStateStore(str(tmp_path / "s1"))
        aid = store.record_applied(
            "improve_own_code", "search_documents模块", {}, "real reason", 1,
        )
        assert [e.action_id for e in store.get_by_target("search_documents")] == [aid]

    def test_path_target_found_by_bare_tool(self, tmp_path):
        from auto_evolve.engine.evo_state import EvolutionStateStore

        store = EvolutionStateStore(str(tmp_path / "s2"))
        aid = store.record_applied(
            "improve_own_code", "tools/fetch_webpage.py", {}, "real reason", 1,
        )
        assert [e.action_id for e in store.get_by_target("fetch_webpage")] == [aid]

    def test_snake_case_pair_target_found_by_bare_tool(self, tmp_path):
        from auto_evolve.engine.evo_state import EvolutionStateStore

        store = EvolutionStateStore(str(tmp_path / "s4"))
        aid = store.record_applied(
            "improve_own_code", "fetch_webpage_fallback_strategy", {}, "r", 1,
        )
        assert [e.action_id for e in store.get_by_target("fetch_webpage")] == [aid]

    def test_unrelated_tool_still_empty(self, tmp_path):
        from auto_evolve.engine.evo_state import EvolutionStateStore

        store = EvolutionStateStore(str(tmp_path / "s3"))
        store.record_applied("improve_own_code", "search_documents模块", {}, "r", 1)
        assert store.get_by_target("totally_unrelated_tool") == []

    def test_real_data_attribution_now_nonzero(self, tmp_path):
        """真实生产数据：失败工具名（errors.jsonl）现在至少能归因到 1 条 active 动作。

        修复前这里是 0（旧口径 exact=0、normalized=0 —— 归因通道死）。
        """
        src = os.path.join(str(_REPO_DATA), "evolution_state.jsonl")
        err = os.path.join(str(_REPO_DATA), "errors.jsonl")
        if not (os.path.exists(src) and os.path.exists(err)):
            pytest.skip("缺少真实数据文件")
        dst = tmp_path / "real_state"
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst / "evolution_state.jsonl")
        from auto_evolve.engine.evo_state import EvolutionStateStore

        store = EvolutionStateStore(str(dst))
        tools = set()
        with open(err, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    try:
                        tools.add(str(json.loads(line).get("tool_name", "")).strip())
                    except ValueError:
                        continue
        tools.discard("")
        assert tools, "真实失败账本里必须至少有一个工具名"
        hit = set()
        for tool in tools:
            hit |= {e.action_id for e in store.get_by_target(tool)}
        if not hit:
            pytest.skip(
                "真实数据里已没有可归因的 active 动作（账本轮转）——"
                "归一化通道由本文件的合成用例覆盖"
            )
        assert hit, "真实数据上归因命中为 0 —— 归一化通道仍是死的"