# -*- coding: utf-8 -*-
"""B5 因果分析静默 TypeError 回归。

生产日志实锤（2026-11-23）：
    B5 因果分析异常(已吞掉): CausalAnalyzer._generate_recommendation()
    takes 2 positional arguments but 3 were given

根因：``_generate_recommendation`` 定义为实例方法却漏写 ``self``，
调用 ``self._generate_recommendation(root_causes, confounders)`` 时
self 被当成第一个参数 → 3 个实参 vs 2 个形参 → TypeError 被 B5 的
except 吞掉 → 因果分析每轮静默失效（B5 形同虚设）。

测试直接走真实 analyze_sync 生产路径，不 mock 协作者。
"""
from __future__ import annotations

import inspect

import pytest

from auto_evolve.engine.causal_analyzer import CausalAnalyzer


def test_generate_recommendation_signature_accepts_instance_call():
    """实例方法必须显式声明 self，否则 self._generate_recommendation(a,b) 必炸。"""
    sig = inspect.signature(CausalAnalyzer._generate_recommendation)
    params = list(sig.parameters.keys())
    assert params and params[0] == "self", (
        f"_generate_recommendation 是实例方法，首参必须是 self；实际 {params}"
    )


def test_generate_recommendation_callable_on_instance():
    """真实实例调用（含 self）不得抛 TypeError。"""
    analyzer = object.__new__(CausalAnalyzer)
    result = analyzer._generate_recommendation([], [])
    assert isinstance(result, str)
    assert result  # 空根因时也应有兜底建议


def test_dedup_proposals_by_target_keeps_first():
    """同 target 的重复提案一轮只保留首个，避免单轮刷 8 次同一伪程序。

    生产实证（2026-11-23 round 1008）：pp_169fd40b4deb 单轮被采纳 8 次，
    全 adopted=False，但每次都走一遍 _adopt_and_archive + ProgramDB 失败记录。
    """
    from auto_evolve.engine.rsi_loop import _dedup_proposals_by_target

    proposals = [
        {"name": "promote_a_1", "target": "pseudo_program:pp_a", "should_adopt": True},
        {"name": "promote_b", "target": "pseudo_program:pp_b", "should_adopt": True},
        {"name": "promote_a_2", "target": "pseudo_program:pp_a", "should_adopt": True},
        {"name": "promote_a_3", "target": "pseudo_program:pp_a", "should_adopt": True},
    ]
    kept, skipped = _dedup_proposals_by_target(proposals)
    assert len(kept) == 2, kept
    assert [p["name"] for p in kept] == ["promote_a_1", "promote_b"]
    assert len(skipped) == 2


def test_dedup_does_not_touch_rejected_proposals():
    """非采纳提案不参与去重（去重只作用于进入采纳循环的集合）。"""
    from auto_evolve.engine.rsi_loop import _dedup_proposals_by_target

    proposals = [
        {"name": "ok", "target": "pp_a", "should_adopt": True},
        {"name": "skip_a", "target": "pp_a", "should_adopt": False},
        {"name": "skip_a2", "target": "pp_a", "should_adopt": False},
    ]
    kept, skipped = _dedup_proposals_by_target(proposals)
    assert [p["name"] for p in kept] == ["ok", "skip_a", "skip_a2"]
    assert skipped == []


def test_root_cause_classifier_referenced_with_owner():
    """RootCauseClassifier 是 CausalAnalyzer 内部类，必须带所有者引用。

    生产日志实锤：B5 因果分析异常: name 'RootCauseClassifier' is not defined
    （197 行裸调用 + 555 行裸调用，均漏了 self. 前缀）。
    """
    import inspect
    from auto_evolve.engine import causal_analyzer

    src = inspect.getsource(causal_analyzer)
    # 不允许裸调用（排除定义行与属性访问）
    bad = [
        line.strip()
        for line in src.splitlines()
        if "RootCauseClassifier(" in line
        and "self." not in line
        and "CausalAnalyzer." not in line
        and "class " not in line
    ]
    assert not bad, f"内部类裸调用会 NameError: {bad}"


def test_recommendation_with_root_causes_uses_owned_classifier():
    """有根因时 _generate_recommendation 必须能解析内部类。"""
    from auto_evolve.engine.causal_analyzer import CausalAnalyzer, CausalEdge

    analyzer = object.__new__(CausalAnalyzer)
    edge = CausalEdge(
        source="SMTPAuthenticationError: smtp down",
        target="send_email",
        strength=0.9,
        evidence=["认证失败"],
        edge_type="causal",
    )
    result = analyzer._generate_recommendation([edge], [])
    assert isinstance(result, str) and result


def test_analyze_sync_production_path_does_not_throw():
    """生产调用路径：analyze_sync 最终会调 _generate_recommendation。

    用最小观测输入，断言不抛 TypeError（修复前这里抛异常被 B5 吞掉）。
    """
    analyzer = CausalAnalyzer(data_dir=None)
    obs = [{
        "timestamp": "2026-11-23T00:00:00Z",
        "source": "feedback",
        "tool": "search_documents",
        "content": "工具调用失败: timeout",
        "success": False,
    }]
    report = analyzer.analyze_sync(obs, "search_documents")
    assert report is not None
    assert hasattr(report, "recommendation")
