# -*- coding: utf-8 -*-
"""OpenEvolve 模板随机性（template stochasticity）移植测试。

OpenEvolve 的核心洞察：LLM 在相同提示词下倾向于收敛到同一解法，
导致进化多样性塌缩。模板随机性通过随机变换提示词中「改进指导」
的措辞和侧重，引导模型每轮探索不同改进方向。

设计契约：
1. 每次调用返回非空指导字符串
2. 包含核心安全约束（保持公共 API / 向后兼容 / 小而安全）
3. 多次调用产生多样化输出（不同侧重方向）
4. 支持随机种子注入（可测试性）
"""
from __future__ import annotations

import random

import pytest


def _guidance(**kwargs):
    from auto_evolve.engine.llm_rsi import stochastic_improve_guidance
    return stochastic_improve_guidance(**kwargs)


class TestStochasticImproveGuidance:
    """stochastic_improve_guidance 基本契约。"""

    def test_returns_non_empty_string(self):
        g = _guidance()
        assert isinstance(g, str)
        assert len(g.strip()) > 20

    def test_contains_safety_constraints(self):
        """无论怎么随机，核心安全约束必须在。"""
        g = _guidance()
        assert "兼容" in g or "向后" in g
        assert "公共" in g or "API" in g or "类" in g

    def test_multiple_calls_produce_variety(self):
        """100 次调用应产生 >1 种不同输出（随机性生效）。"""
        results = set()
        for _ in range(100):
            results.add(_guidance())
        assert len(results) > 1

    def test_seed_reproducible(self):
        """相同种子产生相同输出。"""
        g1 = _guidance(seed=42)
        g2 = _guidance(seed=42)
        assert g1 == g2

    def test_different_seeds_likely_different(self):
        """不同种子大概率产生不同输出。"""
        g1 = _guidance(seed=1)
        g2 = _guidance(seed=2)
        # 允许极小概率碰撞，但正常应不同
        assert g1 != g2

    def test_all_templates_are_valid(self):
        """每个模板单独渲染都不含未替换占位符。"""
        from auto_evolve.engine.llm_rsi import _IMPROVE_GUIDANCE_TEMPLATES
        assert len(_IMPROVE_GUIDANCE_TEMPLATES) >= 4
        for tpl in _IMPROVE_GUIDANCE_TEMPLATES:
            assert isinstance(tpl, str)
            assert len(tpl) > 30
            # 不应有未替换的 format 占位符
            assert "{" not in tpl or "{{" in tpl

    def test_templates_cover_different_focuses(self):
        """模板应覆盖不同改进侧重（防御/性能/边界/日志等）。"""
        from auto_evolve.engine.llm_rsi import _IMPROVE_GUIDANCE_TEMPLATES
        all_text = " ".join(_IMPROVE_GUIDANCE_TEMPLATES)
        # 至少覆盖 3 种不同侧重方向
        focuses = 0
        if "防御" in all_text or "校验" in all_text or "检查" in all_text:
            focuses += 1
        if "性能" in all_text or "效率" in all_text or "缓存" in all_text:
            focuses += 1
        if "边界" in all_text or "异常" in all_text or "错误" in all_text:
            focuses += 1
        if "日志" in all_text or "可观测" in all_text or "诊断" in all_text:
            focuses += 1
        if "简化" in all_text or "重构" in all_text or "清晰" in all_text:
            focuses += 1
        assert focuses >= 3

    def test_original_guidance_sometimes_returned(self):
        """保留一定概率返回原始指导（维持基线一致性）。
        200 次中原始指导出现率应 >0%（不强制每次出现，但不应永远不出现）。"""
        from auto_evolve.engine.llm_rsi import _ORIGINAL_GUIDANCE
        hit = sum(1 for _ in range(200) if _guidance() == _ORIGINAL_GUIDANCE)
        # 原始指导应有出场机会（概率 ~30%）
        assert hit > 0

    def test_no_template_leaks_internal_state(self):
        """指导文本不应泄露内部变量名或实现细节。"""
        for _ in range(20):
            g = _guidance()
            assert "_IMPROVE" not in g
            assert "template" not in g.lower() or "模板" in g