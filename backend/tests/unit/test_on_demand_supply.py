# -*- coding: utf-8 -*-
"""按需供给架构 (On-Demand Supply) 测试套件

TDD测试：先写测试，再写实现。
覆盖S1-S5五个维度。
"""
from __future__ import annotations

import sys
import time
import json
import hashlib
import asyncio
import importlib
import importlib.util
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from unittest.mock import MagicMock, patch

import pytest


# ===========================================================================
# S3: AdaptiveContextConfig — 模型成本感知压缩触发
# ===========================================================================

class TestAdaptiveContextConfig:
    """S3: 根据模型成本动态调整压缩触发阈值"""

    def test_default_trigger_ratio_unchanged(self):
        """默认行为：不传cost时，trigger_ratio保持原值0.8"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig()
        assert cfg.get_trigger_ratio() == 0.8

    def test_cheap_model_higher_threshold(self):
        """便宜模型(cost<0.5)：触发阈值提高到0.95，减少不必要的压缩"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig()
        ratio = cfg.get_trigger_ratio(cost_per_mtoken=0.1)
        assert ratio == 0.95

    def test_expensive_model_lower_threshold(self):
        """贵模型(cost>5.0)：触发阈值降低到0.7，更早压缩节省成本"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig()
        ratio = cfg.get_trigger_ratio(cost_per_mtoken=10.0)
        assert ratio == 0.7

    def test_midrange_model_default_threshold(self):
        """中等成本模型(0.5-5.0)：使用默认阈值0.8"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig()
        ratio = cfg.get_trigger_ratio(cost_per_mtoken=2.0)
        assert ratio == 0.8

    def test_inherits_context_config(self):
        """AdaptiveContextConfig应继承ContextConfig的所有字段"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig()
        # 继承自ContextConfig的字段
        assert cfg.trigger_ratio == 0.8
        assert cfg.reserve_ratio == 0.1
        assert cfg.tool_result_limit == 3000

    def test_custom_thresholds_override(self):
        """自定义阈值覆盖默认值"""
        from yanzhiticore.on_demand.adaptive_config import AdaptiveContextConfig
        cfg = AdaptiveContextConfig(
            cheap_model_threshold=0.9,
            expensive_model_threshold=0.6,
        )
        assert cfg.get_trigger_ratio(cost_per_mtoken=0.1) == 0.9
        assert cfg.get_trigger_ratio(cost_per_mtoken=10.0) == 0.6


# ===========================================================================
# S2: FewShotSelector — 动态Few-shot示例选择
# ===========================================================================

class TestFewShotSelector:
    """S2: 按query语义相关性动态选择few-shot示例"""

    def _make_examples(self):
        from yanzhiticore.on_demand.few_shot_selector import FewShotExample
        return [
            FewShotExample(
                query="如何创建Python虚拟环境",
                response="使用 python -m venv myenv 创建虚拟环境",
                embedding=[0.1, 0.9, 0.0],  # Python相关
            ),
            FewShotExample(
                query="如何部署Docker容器",
                response="使用 docker run -d --name myapp image:tag",
                embedding=[0.9, 0.1, 0.0],  # Docker相关
            ),
            FewShotExample(
                query="如何写React组件",
                response="使用 function Component() { return <div/> }",
                embedding=[0.0, 0.1, 0.9],  # React相关
            ),
        ]

    def test_select_with_embedding_returns_relevant(self):
        """有embedding时，返回与query最相关的示例"""
        from yanzhiticore.on_demand.few_shot_selector import FewShotSelector
        examples = self._make_examples()
        selector = FewShotSelector(examples, max_examples=2)
        # query embedding接近Python示例
        selected = selector.select("venv", query_embedding=[0.1, 0.9, 0.0])
        assert len(selected) == 2
        # 第一个应该是最相关的Python示例
        assert "Python" in selected[0].response or "venv" in selected[0].response

    def test_select_without_embedding_returns_random_subset(self):
        """无embedding时，降级为随机选择（不崩溃）"""
        from yanzhiticore.on_demand.few_shot_selector import FewShotSelector
        examples = self._make_examples()
        selector = FewShotSelector(examples, max_examples=2)
        selected = selector.select("anything", query_embedding=None)
        assert len(selected) == 2
        assert all(s in examples for s in selected)

    def test_select_empty_examples_returns_empty(self):
        """空示例列表返回空"""
        from yanzhiticore.on_demand.few_shot_selector import FewShotSelector
        selector = FewShotSelector([], max_examples=3)
        selected = selector.select("query", query_embedding=[0.1, 0.2])
        assert selected == []

    def test_max_examples_limits_count(self):
        """max_examples限制返回数量"""
        from yanzhiticore.on_demand.few_shot_selector import FewShotSelector
        examples = self._make_examples()
        selector = FewShotSelector(examples, max_examples=1)
        selected = selector.select("venv", query_embedding=[0.1, 0.9, 0.0])
        assert len(selected) == 1

    def test_select_skips_examples_without_embedding(self):
        """跳过没有embedding的示例"""
        from yanzhiticore.on_demand.few_shot_selector import FewShotExample, FewShotSelector
        examples = [
            FewShotExample(query="q1", response="r1", embedding=None),
            FewShotExample(query="q2", response="r2", embedding=[0.5, 0.5]),
        ]
        selector = FewShotSelector(examples, max_examples=2)
        selected = selector.select("test", query_embedding=[0.5, 0.5])
        assert len(selected) == 1
        assert selected[0].response == "r2"


# ===========================================================================
# S2: smart_truncate — 结构感知截断
# ===========================================================================

class TestSmartTruncate:
    """S2: 结构感知截断，保留头尾关键信息"""

    def test_short_content_unchanged(self):
        """短内容不截断"""
        from yanzhiticore.on_demand.smart_truncate import smart_truncate
        content = "short content"
        result = smart_truncate(content, limit=100)
        assert result == content

    def test_long_content_keeps_head_and_tail(self):
        """长内容保留头部和尾部"""
        from yanzhiticore.on_demand.smart_truncate import smart_truncate
        content = "A" * 1000
        result = smart_truncate(content, limit=100)
        # 头部保留约40%
        assert result.startswith("A" * 40)
        # 尾部保留约40%
        assert result.endswith("A" * 40)
        # 中间有省略标记
        assert "omitted" in result

    def test_exact_limit_unchanged(self):
        """恰好等于limit时不截断"""
        from yanzhiticore.on_demand.smart_truncate import smart_truncate
        content = "A" * 100
        result = smart_truncate(content, limit=100)
        assert result == content

    def test_code_content_preserves_structure(self):
        """代码内容保留结构（头部import+尾部逻辑）"""
        from yanzhiticore.on_demand.smart_truncate import smart_truncate
        code = "import os\nimport sys\n" + "# middle\n" * 100 + "def main():\n    pass\n"
        result = smart_truncate(code, limit=80, content_type="code")
        # 头部import保留
        assert "import" in result
        # 尾部def保留
        assert "def main" in result

    def test_truncate_reports_omitted_count(self):
        """截断结果包含省略的字符数"""
        from yanzhiticore.on_demand.smart_truncate import smart_truncate
        content = "A" * 1000
        result = smart_truncate(content, limit=100)
        # 应包含省略字符数信息
        assert "chars omitted" in result or "omitted" in result


# ===========================================================================
# S5: ResponseCache — 响应缓存
# ===========================================================================

class TestResponseCache:
    """S5: 语义等价请求共享响应"""

    def _make_cache(self, max_size=100, ttl=3600):
        from yanzhiticore.on_demand.response_cache import ResponseCache
        return ResponseCache(max_size=max_size, ttl_seconds=ttl)

    def test_cache_miss_returns_none(self):
        """缓存未命中返回None"""
        cache = self._make_cache()
        result = cache.get([{"role": "user", "content": "hello"}], "gpt-4")
        assert result is None

    def test_cache_hit_returns_response(self):
        """缓存命中返回响应"""
        cache = self._make_cache()
        messages = [{"role": "user", "content": "hello"}]
        cache.put(messages, "gpt-4", "Hi there!")
        result = cache.get(messages, "gpt-4")
        assert result == "Hi there!"

    def test_different_model_different_cache(self):
        """不同模型使用不同缓存"""
        cache = self._make_cache()
        messages = [{"role": "user", "content": "hello"}]
        cache.put(messages, "gpt-4", "GPT-4 response")
        cache.put(messages, "claude-3", "Claude response")
        assert cache.get(messages, "gpt-4") == "GPT-4 response"
        assert cache.get(messages, "claude-3") == "Claude response"

    def test_different_content_different_cache(self):
        """不同内容使用不同缓存"""
        cache = self._make_cache()
        cache.put([{"role": "user", "content": "hello"}], "gpt-4", "Hi")
        cache.put([{"role": "user", "content": "bye"}], "gpt-4", "Bye")
        assert cache.get([{"role": "user", "content": "hello"}], "gpt-4") == "Hi"
        assert cache.get([{"role": "user", "content": "bye"}], "gpt-4") == "Bye"

    def test_expired_entry_returns_none(self):
        """过期条目返回None"""
        cache = self._make_cache(ttl=0.01)  # 10ms TTL
        messages = [{"role": "user", "content": "hello"}]
        cache.put(messages, "gpt-4", "Hi")
        time.sleep(0.02)  # 等待过期
        result = cache.get(messages, "gpt-4")
        assert result is None

    def test_max_size_eviction(self):
        """超过max_size时驱逐最旧条目"""
        cache = self._make_cache(max_size=2)
        cache.put([{"role": "user", "content": "a"}], "m", "A")
        time.sleep(0.01)
        cache.put([{"role": "user", "content": "b"}], "m", "B")
        time.sleep(0.01)
        cache.put([{"role": "user", "content": "c"}], "m", "C")
        # a应该被驱逐
        assert cache.get([{"role": "user", "content": "a"}], "m") is None
        assert cache.get([{"role": "user", "content": "b"}], "m") == "B"
        assert cache.get([{"role": "user", "content": "c"}], "m") == "C"

    def test_ignores_non_semantic_fields(self):
        """忽略message ID等非语义字段"""
        cache = self._make_cache()
        # 语义相同但ID不同
        cache.put([{"role": "user", "content": "hello", "id": "msg-1"}], "m", "Hi")
        result = cache.get([{"role": "user", "content": "hello", "id": "msg-2"}], "m")
        assert result == "Hi"


# ===========================================================================
# S1: module_lifecycle — 模块生命周期管理（加载+卸载）
# ===========================================================================

class TestModuleLifecycle:
    """S1: 可选模块加载与超时卸载"""

    def test_load_optional_success(self):
        """成功加载存在的模块"""
        from yanzhiticore.on_demand.module_lifecycle import load_optional
        # json是标准库，一定存在
        mod = load_optional("json")
        assert mod is not None
        assert hasattr(mod, "dumps")

    def test_load_optional_missing_returns_none(self):
        """缺失模块返回None而非抛异常"""
        from yanzhiticore.on_demand.module_lifecycle import load_optional
        mod = load_optional("nonexistent_module_xyz_12345")
        assert mod is None

    def test_evict_stale_removes_old_modules(self):
        """evict_stale驱逐超时模块"""
        from yanzhiticore.on_demand.module_lifecycle import load_optional, evict_stale, _loaded_optional
        _loaded_optional.clear()
        # 加载一个模块，设置很短的max_age
        load_optional("json")
        # 修改时间戳使其过期
        for name in list(_loaded_optional.keys()):
            _loaded_optional[name] = time.time() - 9999
        evicted = evict_stale(max_age_seconds=1)
        assert "json" in evicted

    def test_evict_stale_keeps_fresh_modules(self):
        """evict_stale保留未超时模块"""
        from yanzhiticore.on_demand.module_lifecycle import load_optional, evict_stale, _loaded_optional
        _loaded_optional.clear()
        load_optional("json")
        evicted = evict_stale(max_age_seconds=3600)
        assert "json" not in evicted

    def test_load_optional_caches_second_call(self):
        """第二次调用返回缓存的模块"""
        from yanzhiticore.on_demand.module_lifecycle import load_optional, _loaded_optional
        _loaded_optional.clear()
        mod1 = load_optional("json")
        mod2 = load_optional("json")
        assert mod1 is mod2


# ===========================================================================
# S1: optional_dep — 可选依赖装饰器
# ===========================================================================

class TestOptionalDep:
    """S1: 可选依赖装饰器，缺失时友好降级"""

    def test_requires_with_available_package(self):
        """可用包正常执行"""
        from yanzhiticore.on_demand.optional_dep import requires

        @requires("json", "JSON processing")
        def process_json():
            import json
            return json.dumps({"ok": True})

        assert process_json() == '{"ok": true}'

    def test_requires_with_missing_package_raises_import_error(self):
        """缺失包抛出ImportError，包含安装提示"""
        from yanzhiticore.on_demand.optional_dep import requires

        @requires("nonexistent_pkg_xyz", "special feature")
        def use_special():
            import nonexistent_pkg_xyz

        with pytest.raises(ImportError) as exc_info:
            use_special()
        assert "nonexistent_pkg_xyz" in str(exc_info.value)
        assert "pip install" in str(exc_info.value)

    def test_requires_preserves_function_name(self):
        """装饰器保留原函数名"""
        from yanzhiticore.on_demand.optional_dep import requires

        @requires("json", "test")
        def my_function():
            pass

        assert my_function.__name__ == "my_function"

    def test_requires_stores_package_name(self):
        """装饰器存储依赖包名"""
        from yanzhiticore.on_demand.optional_dep import requires

        @requires("json", "test")
        def my_function():
            pass

        assert my_function._requires == "json"


# ===========================================================================
# S4: ProgressiveDiscloser — 渐进披露
# ===========================================================================

class TestProgressiveDiscloser:
    """S4: Agent输出渐进披露，summary→key_points→full_detail"""

    def _make_discloser(self):
        from yanzhiticore.on_demand.progressive_disclosure import ProgressiveDiscloser
        return ProgressiveDiscloser()

    def test_full_detail_returns_original(self):
        """FULL_DETAIL级别返回原始内容"""
        from yanzhiticore.on_demand.progressive_disclosure import DisclosureLevel
        discloser = self._make_discloser()
        content = "# Title\nSome content\n## Conclusion\nDone"
        result = discloser.format(content, DisclosureLevel.FULL_DETAIL)
        assert result == content

    def test_summary_returns_conclusion_only(self):
        """SUMMARY级别只返回结论"""
        from yanzhiticore.on_demand.progressive_disclosure import DisclosureLevel
        discloser = self._make_discloser()
        content = "# Analysis\nStep 1\nStep 2\n## Conclusion\nThe answer is 42"
        result = discloser.format(content, DisclosureLevel.SUMMARY)
        assert "42" in result
        assert len(result) < len(content)

    def test_key_points_returns_conclusion_and_steps(self):
        """KEY_POINTS级别返回结论和关键步骤"""
        from yanzhiticore.on_demand.progressive_disclosure import DisclosureLevel
        discloser = self._make_discloser()
        content = "# Analysis\nStep 1\nStep 2\n## Conclusion\nThe answer is 42"
        result = discloser.format(content, DisclosureLevel.KEY_POINTS)
        assert len(result) > 0
        assert len(result) <= len(content)

    def test_empty_content_returns_empty(self):
        """空内容返回空"""
        from yanzhiticore.on_demand.progressive_disclosure import DisclosureLevel
        discloser = self._make_discloser()
        result = discloser.format("", DisclosureLevel.SUMMARY)
        assert result == ""

    def test_no_conclusion_returns_first_section(self):
        """无明确结论时，返回第一段作为摘要"""
        from yanzhiticore.on_demand.progressive_disclosure import DisclosureLevel
        discloser = self._make_discloser()
        content = "This is the first paragraph about something important."
        result = discloser.format(content, DisclosureLevel.SUMMARY)
        assert len(result) > 0
        assert len(result) <= len(content)


# ===========================================================================
# S4: QualityCostProfile — 质量成本可配置
# ===========================================================================

class TestQualityCostProfile:
    """S4: 质量成本权衡配置"""

    def test_faithful_profile_no_compression(self):
        """faithful配置：不压缩"""
        from yanzhiticore.on_demand.quality_cost import PROFILES, QualityCostProfile
        faithful = PROFILES["faithful"]
        assert faithful.max_token_ratio == 1.0
        assert faithful.min_quality_score == 1.0

    def test_balanced_profile_moderate_compression(self):
        """balanced配置：适度压缩"""
        from yanzhiticore.on_demand.quality_cost import PROFILES
        balanced = PROFILES["balanced"]
        assert balanced.max_token_ratio == 0.7
        assert balanced.min_quality_score == 0.8

    def test_aggressive_profile_heavy_compression(self):
        """aggressive配置：激进压缩"""
        from yanzhiticore.on_demand.quality_cost import PROFILES
        aggressive = PROFILES["aggressive"]
        assert aggressive.max_token_ratio == 0.4
        assert aggressive.min_quality_score == 0.6

    def test_custom_profile(self):
        """自定义配置"""
        from yanzhiticore.on_demand.quality_cost import QualityCostProfile
        custom = QualityCostProfile(name="custom", max_token_ratio=0.5, min_quality_score=0.7)
        assert custom.max_token_ratio == 0.5
        assert custom.min_quality_score == 0.7

    def test_all_profiles_have_valid_ranges(self):
        """所有配置的值在有效范围内"""
        from yanzhiticore.on_demand.quality_cost import PROFILES
        for name, profile in PROFILES.items():
            assert 0 < profile.max_token_ratio <= 1.0, f"{name}: max_token_ratio out of range"
            assert 0 < profile.min_quality_score <= 1.0, f"{name}: min_quality_score out of range"


# ===========================================================================
# S2: rag_reorder — RAG文档重排序
# ===========================================================================

class TestRAGReorder:
    """S2: 按query相关性重排序RAG检索结果"""

    def test_reorder_puts_most_relevant_first(self):
        """最相关的文档排在最前面"""
        from yanzhiticore.on_demand.rag_reorder import reorder_by_relevance
        query = "Python virtual environment"
        docs = [
            "Docker container deployment guide",
            "How to create Python venv",
            "React component patterns",
        ]
        result = reorder_by_relevance(query, docs, top_k=3)
        assert "Python venv" in result[0]

    def test_top_k_limits_results(self):
        """top_k限制返回数量"""
        from yanzhiticore.on_demand.rag_reorder import reorder_by_relevance
        query = "test"
        docs = ["doc1 about test", "doc2 about test", "doc3 about test", "doc4 about test"]
        result = reorder_by_relevance(query, docs, top_k=2)
        assert len(result) == 2

    def test_empty_docs_returns_empty(self):
        """空文档列表返回空"""
        from yanzhiticore.on_demand.rag_reorder import reorder_by_relevance
        result = reorder_by_relevance("query", [], top_k=5)
        assert result == []

    def test_no_overlap_still_returns_docs(self):
        """无关键词重叠时仍返回文档（降级为原始顺序）"""
        from yanzhiticore.on_demand.rag_reorder import reorder_by_relevance
        query = "quantum physics"
        docs = ["cooking recipe", "gardening tips"]
        result = reorder_by_relevance(query, docs, top_k=2)
        assert len(result) == 2


# ===========================================================================
# S5: PromptCacheStats — Prompt缓存统计
# ===========================================================================

class TestPromptCacheStats:
    """S5: Prompt Cache命中率追踪"""

    def test_stats_calculation(self):
        """正确计算命中率"""
        from yanzhiticore.on_demand.prompt_cache_stats import PromptCacheStats
        stats = PromptCacheStats(hit_tokens=800, miss_tokens=200)
        assert stats.hit_rate == pytest.approx(0.8, abs=0.01)

    def test_zero_tokens_zero_rate(self):
        """零token时命中率为0"""
        from yanzhiticore.on_demand.prompt_cache_stats import PromptCacheStats
        stats = PromptCacheStats(hit_tokens=0, miss_tokens=0)
        assert stats.hit_rate == 0.0

    def test_all_hit_rate_is_one(self):
        """全部命中时命中率为1"""
        from yanzhiticore.on_demand.prompt_cache_stats import PromptCacheStats
        stats = PromptCacheStats(hit_tokens=1000, miss_tokens=0)
        assert stats.hit_rate == 1.0