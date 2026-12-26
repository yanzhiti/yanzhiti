# -*- coding: utf-8 -*-
"""RetryPolicy / RetryRuleStore / with_retry TDD 测试。"""
from __future__ import annotations

import json
import os
import time

import pytest

from auto_evolve.engine.retry_policy import (
    RetryPolicy,
    RetryRuleStore,
    with_retry,
    get_llm_retry_params,
)


# ─── RetryPolicy 数据类 ───


class TestRetryPolicy:
    """RetryPolicy 数据类序列化/反序列化测试。"""

    def test_default_values(self):
        """默认值：max_retries=3, retry_delay=2.0, source=rsi_evolution。"""
        p = RetryPolicy(target="llm_client")
        assert p.target == "llm_client"
        assert p.max_retries == 3
        assert p.retry_delay == 2.0
        assert p.source == "rsi_evolution"
        assert p.integrated is False
        assert p.created_ts == ""
        assert "HTTPError" in p.retryable_exceptions

    def test_custom_values(self):
        """自定义值正确赋值。"""
        p = RetryPolicy(
            target="search",
            max_retries=5,
            retry_delay=0.5,
            retryable_exceptions=["TimeoutError"],
            source="manual",
            integrated=True,
            created_ts="2026-09-12",
        )
        assert p.target == "search"
        assert p.max_retries == 5
        assert p.retry_delay == 0.5
        assert p.retryable_exceptions == ["TimeoutError"]
        assert p.source == "manual"
        assert p.integrated is True
        assert p.created_ts == "2026-09-12"

    def test_to_dict_roundtrip(self):
        """to_dict → from_dict 往返一致。"""
        p = RetryPolicy(target="fetch", max_retries=7, retry_delay=1.5)
        d = p.to_dict()
        p2 = RetryPolicy.from_dict(d)
        assert p2.target == p.target
        assert p2.max_retries == p.max_retries
        assert p2.retry_delay == p.retry_delay
        assert p2.retryable_exceptions == p.retryable_exceptions

    def test_from_dict_missing_fields_use_defaults(self):
        """from_dict 缺失字段使用默认值。"""
        d = {"target": "x"}
        p = RetryPolicy.from_dict(d)
        assert p.target == "x"
        assert p.max_retries == 3
        assert p.retry_delay == 2.0
        assert p.source == "rsi_evolution"

    def test_from_dict_type_coercion(self):
        """from_dict 对 max_retries/retry_delay 做类型转换。"""
        d = {"target": "x", "max_retries": "4", "retry_delay": "3.5"}
        p = RetryPolicy.from_dict(d)
        assert p.max_retries == 4
        assert isinstance(p.max_retries, int)
        assert p.retry_delay == 3.5
        assert isinstance(p.retry_delay, float)


# ─── RetryRuleStore 持久化 ───


class TestRetryRuleStore:
    """RetryRuleStore JSONL 持久化测试。"""

    def test_append_and_load(self, tmp_path):
        """追加规则后可加载。"""
        store = RetryRuleStore(str(tmp_path / "retry_rules.jsonl"))
        p = RetryPolicy(target="llm_client", max_retries=5)
        store.append(p)
        loaded = store.load()
        assert len(loaded) == 1
        assert loaded[0].target == "llm_client"
        assert loaded[0].max_retries == 5

    def test_load_nonexistent_file(self, tmp_path):
        """文件不存在时返回空列表。"""
        store = RetryRuleStore(str(tmp_path / "nonexistent.jsonl"))
        assert store.load() == []

    def test_latest_for_target(self, tmp_path):
        """latest_for_target 返回指定目标的最新规则。"""
        store = RetryRuleStore(str(tmp_path / "retry_rules.jsonl"))
        store.append(RetryPolicy(target="llm_client", max_retries=3))
        store.append(RetryPolicy(target="search", max_retries=2))
        store.append(RetryPolicy(target="llm_client", max_retries=7))

        latest = store.latest_for_target("llm_client")
        assert latest is not None
        assert latest.max_retries == 7

    def test_latest_for_target_not_found(self, tmp_path):
        """目标不存在时返回 None。"""
        store = RetryRuleStore(str(tmp_path / "retry_rules.jsonl"))
        store.append(RetryPolicy(target="llm_client", max_retries=3))
        assert store.latest_for_target("nonexistent") is None

    def test_all_targets_dedup(self, tmp_path):
        """all_targets 返回每个目标的最新规则（去重）。"""
        store = RetryRuleStore(str(tmp_path / "retry_rules.jsonl"))
        store.append(RetryPolicy(target="llm_client", max_retries=3))
        store.append(RetryPolicy(target="search", max_retries=2))
        store.append(RetryPolicy(target="llm_client", max_retries=7))

        targets = store.all_targets()
        assert len(targets) == 2
        assert targets["llm_client"].max_retries == 7
        assert targets["search"].max_retries == 2

    def test_load_skips_corrupt_lines(self, tmp_path):
        """加载时跳过损坏的 JSONL 行。"""
        path = str(tmp_path / "retry_rules.jsonl")
        # 手动写入混合内容
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps(RetryPolicy(target="ok", max_retries=1).to_dict()) + "\n")
            f.write("not json\n")
            f.write("\n")
            f.write(json.dumps(RetryPolicy(target="ok2", max_retries=2).to_dict()) + "\n")

        store = RetryRuleStore(path)
        loaded = store.load()
        assert len(loaded) == 2
        assert loaded[0].target == "ok"
        assert loaded[1].target == "ok2"

    def test_creates_directory(self, tmp_path):
        """构造时自动创建目录。"""
        nested = tmp_path / "sub" / "dir" / "retry_rules.jsonl"
        store = RetryRuleStore(str(nested))
        store.append(RetryPolicy(target="x"))
        assert os.path.isfile(str(nested))


# ─── with_retry 装饰器 ───


class TestWithRetry:
    """with_retry 装饰器测试。"""

    def test_no_retry_on_success(self):
        """成功时不重试。"""
        call_count = 0

        @with_retry(target="test", default_max_retries=3)
        def ok():
            nonlocal call_count
            call_count += 1
            return "ok"

        result = ok()
        assert result == "ok"
        assert call_count == 1

    def test_retry_on_retryable_exception(self, tmp_path):
        """可重试异常触发重试。"""
        store = RetryRuleStore(str(tmp_path / "r.jsonl"))
        store.append(RetryPolicy(target="test_fn", max_retries=2, retry_delay=0.01))

        call_count = 0

        @with_retry(target="test_fn", rule_store=store)
        def flaky():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ConnectionError("fail")
            return "ok"

        result = flaky()
        assert result == "ok"
        assert call_count == 3  # 1次初始 + 2次重试

    def test_non_retryable_exception_raised_immediately(self, tmp_path):
        """不可重试异常立即抛出。"""
        store = RetryRuleStore(str(tmp_path / "r.jsonl"))
        store.append(
            RetryPolicy(
                target="test_fn",
                max_retries=3,
                retry_delay=0.01,
                retryable_exceptions=["ConnectionError"],
            )
        )

        @with_retry(target="test_fn", rule_store=store)
        def bad():
            raise ValueError("not retryable")

        with pytest.raises(ValueError, match="not retryable"):
            bad()

    def test_exhausted_retries_raises_last_exception(self, tmp_path):
        """重试耗尽后抛出最后一次异常。"""
        store = RetryRuleStore(str(tmp_path / "r.jsonl"))
        store.append(
            RetryPolicy(target="test_fn", max_retries=2, retry_delay=0.01)
        )

        @with_retry(target="test_fn", rule_store=store)
        def always_fail():
            raise TimeoutError("timeout")

        with pytest.raises(TimeoutError, match="timeout"):
            always_fail()

    def test_uses_func_name_when_target_none(self, tmp_path):
        """target=None 时使用函数名。"""
        store = RetryRuleStore(str(tmp_path / "r.jsonl"))
        store.append(
            RetryPolicy(target="my_func", max_retries=1, retry_delay=0.01)
        )

        call_count = 0

        @with_retry(target=None, rule_store=store)
        def my_func():
            nonlocal call_count
            call_count += 1
            if call_count < 2:
                raise ConnectionError("fail")
            return "ok"

        result = my_func()
        assert result == "ok"
        assert call_count == 2

    def test_default_max_retries_without_store(self):
        """无 store 时使用 default_max_retries。"""
        call_count = 0

        @with_retry(target="x", default_max_retries=0, default_retry_delay=0.01)
        def fail_once():
            nonlocal call_count
            call_count += 1
            raise ConnectionError("fail")

        with pytest.raises(ConnectionError):
            fail_once()
        assert call_count == 1  # max_retries=0 → 不重试


# ─── get_llm_retry_params 辅助 ───


class TestGetLlmRetryParams:
    """get_llm_retry_params 辅助函数测试。"""

    def test_returns_params_when_rule_exists(self, tmp_path):
        """有 llm_client 规则时返回参数。"""
        store_path = str(tmp_path / "retry_rules.jsonl")
        store = RetryRuleStore(store_path)
        store.append(RetryPolicy(target="llm_client", max_retries=5, retry_delay=1.5))

        params = get_llm_retry_params(str(tmp_path))
        assert params["max_retries"] == 5
        assert params["retry_delay"] == 1.5
        assert params["integrated"] is True

    def test_returns_empty_when_no_rule(self, tmp_path):
        """无 llm_client 规则时返回空字典。"""
        params = get_llm_retry_params(str(tmp_path))
        assert params == {}

    def test_returns_latest_rule(self, tmp_path):
        """多条规则时返回最新一条。"""
        store_path = str(tmp_path / "retry_rules.jsonl")
        store = RetryRuleStore(store_path)
        store.append(RetryPolicy(target="llm_client", max_retries=3, retry_delay=2.0))
        store.append(RetryPolicy(target="llm_client", max_retries=7, retry_delay=0.5))

        params = get_llm_retry_params(str(tmp_path))
        assert params["max_retries"] == 7
        assert params["retry_delay"] == 0.5