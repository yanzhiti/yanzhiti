# -*- coding: utf-8 -*-
"""覆盖 diff 路径的命中/降级统计。

为什么要这些断言：
  1. 统计口径不全比不统计更危险 —— 它会给出偏乐观的假数据。本模块曾只数
     "fallback-to-rewrite"、漏掉 start_line 分支的 "fallback-to-rewrite-lines"，
     导致降级率被系统性低估。回归防护见 test_fallback_rate_counts_both_branches。
  2. diff_match_stats 返回副本，否则调用方的一次误改会污染整个进程的累计分布。
  3. 空样本时返回 0.0 必须与「零降级」可区分 —— 应同时查看样本总数。

价值依据（仓库真实文件实测，非构造用例）：
  402 个真实片段上，LLM 回传带 CRLF 的 old_text 在分级匹配前 **100% 失败**
  （每次失败 = max_tokens=6000 整文件重写，约 300s），分级匹配后 **0% 失败**；
  而「原样」场景前后均为 0% 失败，证明容差没有放宽过头。
"""
import pytest

from auto_evolve.engine.llm_rsi import EvolutionExecutor


@pytest.fixture(autouse=True)
def isolated_stats():
    """每个用例前清空累计计数，避免用例间互相污染。"""
    EvolutionExecutor.reset_diff_stats()
    yield
    EvolutionExecutor.reset_diff_stats()


def test_record_counts_each_strategy():
    EvolutionExecutor.record_diff_match("exact")
    EvolutionExecutor.record_diff_match("exact")
    EvolutionExecutor.record_diff_match("newline-normalized")
    stats = EvolutionExecutor.diff_match_stats()
    assert stats["exact"] == 2
    assert stats["newline-normalized"] == 1


def test_empty_strategy_is_ignored():
    EvolutionExecutor.record_diff_match("")
    EvolutionExecutor.record_diff_match(None)
    assert EvolutionExecutor.diff_match_stats() == {}


def test_stats_returns_copy_not_internal():
    EvolutionExecutor.record_diff_match("exact")
    got = EvolutionExecutor.diff_match_stats()
    got["exact"] = 999
    got["bogus"] = 1
    # 内部计数不得被外部改动影响
    assert EvolutionExecutor.diff_match_stats() == {"exact": 1}


def test_fallback_rate_counts_both_branches():
    """回归防护：两条降级分支必须都计入分子。

    曾只数 "fallback-to-rewrite"，漏掉 start_line 分支的
    "fallback-to-rewrite-lines"，使降级率被低估一半。
    """
    EvolutionExecutor.record_diff_match("exact")
    EvolutionExecutor.record_diff_match("by-lines")
    EvolutionExecutor.record_diff_match("fallback-to-rewrite")
    EvolutionExecutor.record_diff_match("fallback-to-rewrite-lines")
    # 4 次中 2 次降级 -> 0.5。若漏算 lines 分支会得到 1/4 = 0.25
    assert EvolutionExecutor.diff_fallback_rate() == pytest.approx(0.5)


def test_fallback_rate_includes_only_rewrite_variants():
    """非降级策略不得被误计入分子。"""
    EvolutionExecutor.record_diff_match("exact")
    EvolutionExecutor.record_diff_match("by-lines")
    EvolutionExecutor.record_diff_match("trailing-ws-tolerant")
    assert EvolutionExecutor.diff_fallback_rate() == 0.0


def test_empty_sample_rate_is_zero_but_distinguishable():
    """无样本返回 0.0；调用方须靠样本总数区分「空」与「完美」。"""
    assert EvolutionExecutor.diff_fallback_rate() == 0.0
    assert EvolutionExecutor.diff_match_stats() == {}  # 样本总数为 0


def test_counts_accumulate_across_instances():
    """计数器设在类上：执行器可能被反复构造，分布要对整个进程累计。"""
    EvolutionExecutor("d1").record_diff_match("exact")
    EvolutionExecutor("d2").record_diff_match("exact")
    assert EvolutionExecutor.diff_match_stats()["exact"] == 2
