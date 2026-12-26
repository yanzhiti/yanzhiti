# -*- coding: utf-8 -*-
"""ModelPool 模型池管理器测试。

覆盖：
1. ModelEntry 属性（is_available, success_rate, sort_key）
2. ModelPool discover/acquire/report_ok/report_fail/refresh/status
3. 健康状态机：HEALTHY → DEGRADED → FAILED → 冷却 → DEGRADED → HEALTHY
4. 指数退避冷却
5. 排序策略：健康度 → 优先级 → 成功率 → 最近成功时间
6. _merge_entries 合并逻辑
7. 全局单例 get_model_pool
8. acquire() 当前模型仍可用时继续使用
9. 所有模型不可用时返回 None
"""
from __future__ import annotations

import os
import time
from unittest.mock import patch, MagicMock

import pytest

from auto_evolve.engine.model_pool import (
    ModelEntry,
    ModelHealth,
    ModelPool,
    get_model_pool,
)


# ──── ModelEntry 属性测试 ────


class TestModelEntry:
    """ModelEntry 数据类属性测试。"""

    def test_success_rate_zero_requests(self):
        """无请求时成功率为 0。"""
        entry = ModelEntry(base_url="http://test", model="m1", provider="test")
        assert entry.success_rate == 0.0

    def test_success_rate_calculation(self):
        """成功率 = 总成功 / 总请求。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            total_requests=10, total_successes=7,
        )
        assert entry.success_rate == pytest.approx(0.7)

    def test_is_available_healthy(self):
        """HEALTHY 模型可用。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        assert entry.is_available is True

    def test_is_available_degraded(self):
        """DEGRADED 模型可用。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.DEGRADED,
        )
        assert entry.is_available is True

    def test_is_available_failed_cooling(self):
        """FAILED 且冷却未过不可用。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,  # 1小时后
        )
        assert entry.is_available is False

    def test_is_available_failed_cooled(self):
        """FAILED 但冷却已过可用。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() - 1,  # 已过
        )
        assert entry.is_available is True

    def test_is_available_unknown(self):
        """UNKNOWN 模型可用。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.UNKNOWN,
        )
        assert entry.is_available is True

    def test_sort_key_health_over_priority(self):
        """健康度优先于来源优先级排序。"""
        healthy_low = ModelEntry(
            base_url="http://test", model="m1", provider="kilo",
            priority=2, health=ModelHealth.HEALTHY,
        )
        failed_high = ModelEntry(
            base_url="http://test", model="m2", provider="lmstudio",
            priority=0, health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,
        )
        assert healthy_low.sort_key < failed_high.sort_key

    def test_sort_key_priority_when_same_health(self):
        """同健康度时按优先级排序。"""
        entry_a = ModelEntry(
            base_url="http://test", model="m1", provider="lmstudio",
            priority=0, health=ModelHealth.HEALTHY,
        )
        entry_b = ModelEntry(
            base_url="http://test", model="m2", provider="kilo",
            priority=2, health=ModelHealth.HEALTHY,
        )
        assert entry_a.sort_key < entry_b.sort_key


# ──── ModelPool 核心逻辑测试 ────


class TestModelPool:
    """ModelPool 管理器核心逻辑测试。"""

    def _make_pool_with_entries(self, entries):
        """创建带预设条目的 ModelPool（跳过 discover）。"""
        pool = ModelPool()
        pool._entries = entries
        pool._last_refresh_time = time.time()
        return pool

    def test_acquire_returns_best_available(self):
        """acquire 返回最佳可用模型（健康度优先）。"""
        entries = [
            ModelEntry(
                base_url="http://lmstudio", model="local-model", provider="lmstudio",
                priority=0, health=ModelHealth.FAILED,
                cooldown_until=time.time() + 3600,
            ),
            ModelEntry(
                base_url="http://kilo", model="free-model", provider="kilo",
                priority=2, health=ModelHealth.HEALTHY,
                last_success_time=time.time(),
            ),
        ]
        pool = self._make_pool_with_entries(entries)
        result = pool.acquire()
        assert result is not None
        assert result.model == "free-model"
        assert result.health == ModelHealth.HEALTHY

    def test_acquire_returns_none_when_all_unavailable(self):
        """所有模型不可用时 acquire 返回 None。"""
        entries = [
            ModelEntry(
                base_url="http://test", model="m1", provider="test",
                health=ModelHealth.FAILED,
                cooldown_until=time.time() + 3600,
            ),
        ]
        pool = self._make_pool_with_entries(entries)
        assert pool.acquire() is None

    def test_acquire_reuses_current_if_available(self):
        """当前模型仍可用时继续使用。"""
        healthy = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            priority=0, health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([healthy])
        pool._current_entry = healthy
        result = pool.acquire()
        assert result is healthy  # 同一对象

    def test_acquire_switches_when_current_failed(self):
        """当前模型 FAILED 时自动切换。"""
        failed = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,
        )
        healthy = ModelEntry(
            base_url="http://test2", model="m2", provider="test2",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([failed, healthy])
        pool._current_entry = failed
        result = pool.acquire()
        assert result is healthy

    def test_report_ok_degraded_to_healthy(self):
        """连续成功 RECOVER_THRESHOLD 次从 DEGRADED 恢复到 HEALTHY。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.DEGRADED,
        )
        pool = self._make_pool_with_entries([entry])
        for _ in range(ModelPool.RECOVER_THRESHOLD):
            pool.report_ok(entry)
        assert entry.health == ModelHealth.HEALTHY
        assert entry.consecutive_failures == 0

    def test_report_ok_failed_to_degraded(self):
        """FAILED 模型成功后恢复为 DEGRADED。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,
        )
        pool = self._make_pool_with_entries([entry])
        pool.report_ok(entry)
        assert entry.health == ModelHealth.DEGRADED
        assert entry.cooldown_until == 0

    def test_report_fail_degraded(self):
        """1次失败标记为 DEGRADED。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        pool.report_fail(entry)
        assert entry.health == ModelHealth.DEGRADED
        assert entry.consecutive_failures == 1

    def test_report_fail_failed_with_cooldown(self):
        """FAIL_THRESHOLD 次失败标记为 FAILED + 指数退避冷却。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        # 连续失败 FAIL_THRESHOLD 次
        for i in range(ModelPool.FAIL_THRESHOLD):
            pool.report_fail(entry)
        assert entry.health == ModelHealth.FAILED
        assert entry.cooldown_until > time.time()
        # 冷却时间应为 COOLDOWN_BASE (首次)
        expected_cooldown = ModelPool.COOLDOWN_BASE
        actual_cooldown = entry.cooldown_until - entry.last_failure_time
        assert actual_cooldown == pytest.approx(expected_cooldown, abs=1.0)

    def test_report_fail_exponential_backoff(self):
        """连续失败超过阈值后冷却时间指数增长。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        # 首次达到 FAILED
        for _ in range(ModelPool.FAIL_THRESHOLD):
            pool.report_fail(entry)
        first_cooldown = entry.cooldown_until - entry.last_failure_time
        # 继续失败（模拟冷却后重试仍失败）
        entry.health = ModelHealth.DEGRADED  # 模拟冷却后恢复
        entry.cooldown_until = 0
        for _ in range(ModelPool.FAIL_THRESHOLD):
            pool.report_fail(entry)
        second_cooldown = entry.cooldown_until - entry.last_failure_time
        # 第二次冷却应为第一次的 2 倍
        assert second_cooldown > first_cooldown

    def test_report_fail_clears_current(self):
        """当前模型 FAILED 时清除 current_entry 触发切换。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        pool._current_entry = entry
        for _ in range(ModelPool.FAIL_THRESHOLD):
            pool.report_fail(entry)
        assert pool.current is None

    def test_report_ok_updates_stats(self):
        """report_ok 更新统计计数。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        pool.report_ok(entry)
        assert entry.total_requests == 1
        assert entry.total_successes == 1
        assert entry.consecutive_successes == 1
        assert entry.consecutive_failures == 0
        assert entry.last_success_time > 0

    def test_report_fail_updates_stats(self):
        """report_fail 更新统计计数。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="test",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry])
        pool.report_fail(entry)
        assert entry.total_requests == 1
        assert entry.total_failures == 1
        assert entry.consecutive_failures == 1
        assert entry.consecutive_successes == 0
        assert entry.last_failure_time > 0

    def test_status_returns_summary(self):
        """status 返回正确的摘要信息。"""
        healthy = ModelEntry(
            base_url="http://test1", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        failed = ModelEntry(
            base_url="http://test2", model="m2", provider="p2",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,
        )
        pool = self._make_pool_with_entries([healthy, failed])
        pool._current_entry = healthy
        s = pool.status()
        assert s["total_models"] == 2
        assert s["available_models"] == 1
        assert s["current"]["model"] == "m1"
        assert len(s["entries"]) == 2


# ──── _merge_entries 测试 ────


class TestMergeEntries:
    """_merge_entries 合并逻辑测试。"""

    def test_merge_preserves_stats(self):
        """合并时保留旧条目的统计数据。"""
        pool = ModelPool()
        old = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            total_requests=100, total_successes=80,
            consecutive_successes=5,
        )
        new = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        merged = pool._merge_entries([old], [new])
        assert len(merged) == 1
        assert merged[0].total_requests == 100
        assert merged[0].total_successes == 80

    def test_merge_updates_health(self):
        """合并时更新健康状态。"""
        pool = ModelPool()
        old = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            total_requests=10,
        )
        new = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 60,
        )
        merged = pool._merge_entries([old], [new])
        assert merged[0].health == ModelHealth.FAILED
        assert merged[0].cooldown_until > 0

    def test_merge_recovery_clears_cooldown(self):
        """探测恢复 HEALTHY 时清除冷却时间。"""
        pool = ModelPool()
        old = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.FAILED,
            cooldown_until=time.time() + 3600,
            total_requests=10,
        )
        new = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            last_success_time=time.time(),
        )
        merged = pool._merge_entries([old], [new])
        assert merged[0].health == ModelHealth.HEALTHY
        assert merged[0].cooldown_until == 0

    def test_merge_adds_new_entries(self):
        """合并时添加新发现的条目。"""
        pool = ModelPool()
        old_entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        new_entry = ModelEntry(
            base_url="http://test2", model="m2", provider="p2",
            health=ModelHealth.HEALTHY,
        )
        merged = pool._merge_entries([old_entry], [old_entry, new_entry])
        assert len(merged) == 2

    def test_merge_failed_inherits_cooldown(self):
        """探测 FAILED 时继承新条目的冷却时间。"""
        pool = ModelPool()
        cooldown_val = time.time() + 120
        old = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            total_requests=10,
        )
        new = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.FAILED,
            cooldown_until=cooldown_val,
        )
        merged = pool._merge_entries([old], [new])
        assert merged[0].cooldown_until == cooldown_val


# ──── 全局单例测试 ────


class TestGlobalSingleton:
    """get_model_pool 全局单例测试。"""

    def test_singleton_returns_same_instance(self):
        """多次调用返回同一实例。"""
        # 重置单例
        import auto_evolve.engine.model_pool as mp
        mp._pool_instance = None
        pool1 = get_model_pool()
        pool2 = get_model_pool()
        assert pool1 is pool2
        # 清理
        mp._pool_instance = None


# ──── discover 集成测试（mock 网络调用）────


class TestDiscoverWithMock:
    """discover 集成测试（mock 网络调用）。"""

    def test_discover_with_all_endpoints_down(self):
        """所有端点不可达时 discover 返回 0 个可用。"""
        pool = ModelPool()
        with patch.object(pool, "_probe_entry", return_value=False):
            with patch.object(pool, "_fetch_remote_model_ids", return_value=[]):
                available = pool.discover()
        assert available == 0

    def test_discover_finds_available_models(self):
        """discover 找到可用模型。"""
        pool = ModelPool()
        call_count = 0

        def mock_probe(entry, timeout=10):
            nonlocal call_count
            call_count += 1
            # 三次探测中1次成功
            return call_count % 3 == 1

        with patch.object(pool, "_probe_entry", side_effect=mock_probe):
            with patch.object(pool, "_fetch_remote_model_ids", return_value=[]):
                with patch.object(pool, "_discover_env_models", return_value=[]):
                    available = pool.discover()
        assert available > 0

    def test_refresh_skips_if_too_recent(self):
        """距上次刷新太近时 refresh 跳过重探测。"""
        pool = ModelPool()
        pool._last_refresh_time = time.time()  # 刚刚刷新
        pool._entries = [
            ModelEntry(
                base_url="http://test", model="m1", provider="test",
                health=ModelHealth.HEALTHY,
            ),
        ]
        # refresh 应该直接返回可用数，不调用 discover
        available = pool.refresh()
        assert available == 1

    def test_refresh_calls_discover_after_interval(self):
        """超过刷新间隔后 refresh 调用 discover。"""
        pool = ModelPool()
        pool._last_refresh_time = time.time() - pool._refresh_interval - 1
        with patch.object(pool, "discover", return_value=5) as mock_discover:
            available = pool.refresh()
            mock_discover.assert_called_once()
        assert available == 5


# ──── 持久化测试 ────


class TestPersistence:
    """ModelPool 持久化 save_state/load_state 测试。"""

    def _make_pool_with_entries(self, entries, tmp_path=None):
        """创建带条目的 ModelPool，可选指定 data_dir。"""
        pool = ModelPool()
        pool._entries = entries
        pool._last_refresh_time = time.time()
        if tmp_path is not None:
            pool._data_dir = str(tmp_path)
        return pool

    def test_save_state_creates_file(self, tmp_path):
        """save_state 在 data_dir 下创建 model_pool_state.json。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            total_requests=50, total_successes=45, total_failures=5,
        )
        pool = self._make_pool_with_entries([entry], tmp_path)
        pool.save_state()
        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()

    def test_save_state_json_structure(self, tmp_path):
        """save_state 输出正确的 JSON 结构。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
            total_requests=50, total_successes=45, total_failures=5,
            consecutive_successes=3, consecutive_failures=0,
            last_success_time=1000.0, last_failure_time=500.0,
            cooldown_until=0.0,
        )
        pool = self._make_pool_with_entries([entry], tmp_path)
        pool.save_state()
        import json
        state_file = tmp_path / "model_pool_state.json"
        data = json.loads(state_file.read_text(encoding="utf-8"))
        assert data["version"] == 2
        assert "request_count" in data
        assert len(data["entries"]) == 1
        e = data["entries"][0]
        assert e["base_url"] == "http://test"
        assert e["model"] == "m1"
        assert e["health"] == "healthy"
        assert e["total_requests"] == 50
        assert e["total_successes"] == 45

    def test_load_state_restores_entries(self, tmp_path):
        """load_state 从文件恢复模型健康状态。"""
        import json
        state_file = tmp_path / "model_pool_state.json"
        state_data = {
            "version": 1,
            "entries": [{
                "base_url": "http://test", "model": "m1", "provider": "p1",
                "priority": 0, "health": "failed",
                "consecutive_failures": 5, "consecutive_successes": 0,
                "total_requests": 100, "total_successes": 80, "total_failures": 20,
                "last_success_time": 1000.0, "last_failure_time": 2000.0,
                "last_probe_time": 1500.0, "cooldown_until": 3000.0,
                "auth_header": None,
            }],
        }
        state_file.write_text(json.dumps(state_data, ensure_ascii=False), encoding="utf-8")

        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        loaded = pool.load_state()
        assert len(loaded) == 1
        assert loaded[0].health == ModelHealth.FAILED
        assert loaded[0].total_requests == 100
        assert loaded[0].cooldown_until == 3000.0

    def test_load_state_merges_with_discover(self, tmp_path):
        """load_state 与 discover 合并保留历史统计。"""
        import json
        state_file = tmp_path / "model_pool_state.json"
        state_data = {
            "version": 1,
            "entries": [{
                "base_url": "http://test", "model": "m1", "provider": "p1",
                "priority": 0, "health": "healthy",
                "consecutive_failures": 0, "consecutive_successes": 10,
                "total_requests": 100, "total_successes": 95, "total_failures": 5,
                "last_success_time": 1000.0, "last_failure_time": 500.0,
                "last_probe_time": 1500.0, "cooldown_until": 0.0,
                "auth_header": None,
            }],
        }
        state_file.write_text(json.dumps(state_data, ensure_ascii=False), encoding="utf-8")

        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        # 模拟 discover：先加载历史状态，再与探测结果合并
        pool._entries = pool.load_state()
        # 探测发现同一模型（新探测结果无统计）
        new_entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        merged = pool._merge_entries(pool._entries, [new_entry])
        # 合并后保留历史统计
        assert merged[0].total_requests == 100
        assert merged[0].total_successes == 95

    def test_load_state_nonexistent_file(self, tmp_path):
        """load_state 文件不存在时返回空列表。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        loaded = pool.load_state()
        assert loaded == []

    def test_load_state_corrupt_json(self, tmp_path):
        """load_state 损坏 JSON 时返回空列表不崩溃。"""
        state_file = tmp_path / "model_pool_state.json"
        state_file.write_text("NOT VALID JSON{{{{", encoding="utf-8")
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        loaded = pool.load_state()
        assert loaded == []

    def test_save_load_roundtrip(self, tmp_path):
        """save 与 load 往返一致。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            priority=1, health=ModelHealth.DEGRADED,
            consecutive_failures=1, consecutive_successes=0,
            total_requests=200, total_successes=180, total_failures=20,
            last_success_time=1000.0, last_failure_time=2000.0,
            last_probe_time=1500.0, cooldown_until=0.0,
            auth_header="Bearer test",
        )
        pool = self._make_pool_with_entries([entry], tmp_path)
        pool.save_state()

        pool2 = ModelPool()
        pool2._data_dir = str(tmp_path)
        loaded = pool2.load_state()
        assert len(loaded) == 1
        le = loaded[0]
        assert le.base_url == "http://test"
        assert le.model == "m1"
        assert le.health == ModelHealth.DEGRADED
        assert le.total_requests == 200
        assert le.consecutive_failures == 1
        assert le.auth_header == "Bearer test"

    def test_save_state_skips_when_no_data_dir(self):
        """无 data_dir 时 save_state 不崩溃（静默跳过）。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        pool = ModelPool()
        pool._entries = [entry]
        pool._last_refresh_time = time.time()
        # _data_dir 为空
        pool.save_state()  # 不应崩溃

    def test_auto_save_on_failed_transition(self, tmp_path):
        """report_fail 触发 FAILED 状态转换时自动 save_state。"""
        entry = ModelEntry(
            base_url="http://test", model="m1", provider="p1",
            health=ModelHealth.HEALTHY,
        )
        pool = self._make_pool_with_entries([entry], tmp_path)
        # 连续失败达到阈值
        for _ in range(ModelPool.FAIL_THRESHOLD):
            pool.report_fail(entry)
        # 应自动保存
        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()

    def test_auto_load_on_discover(self, tmp_path):
        """discover 时自动加载历史状态并合并。"""
        import json
        from auto_evolve.engine.model_pool import ENDPOINTS
        # 使用 LM Studio 默认 base_url 以便合并能匹配
        lmstudio_url = ENDPOINTS[0]["base_url"]
        state_file = tmp_path / "model_pool_state.json"
        state_data = {
            "version": 1,
            "entries": [{
                "base_url": lmstudio_url, "model": "m1", "provider": "lmstudio",
                "priority": 0, "health": "healthy",
                "consecutive_failures": 0, "consecutive_successes": 10,
                "total_requests": 50, "total_successes": 48, "total_failures": 2,
                "last_success_time": 1000.0, "last_failure_time": 500.0,
                "last_probe_time": 1500.0, "cooldown_until": 0.0,
                "auth_header": None,
            }],
        }
        state_file.write_text(json.dumps(state_data, ensure_ascii=False), encoding="utf-8")

        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        # mock 探测返回同一模型
        with patch.object(pool, "_probe_entry", return_value=True):
            with patch.object(pool, "_fetch_remote_model_ids", return_value=[]):
                with patch.object(pool, "_discover_env_models", return_value=[]):
                    # 临时修改 LM Studio 默认的模型列表
                    saved_models = ENDPOINTS[0]["models"]
                    ENDPOINTS[0]["models"] = ["m1"]
                    try:
                        pool.discover()
                    finally:
                        ENDPOINTS[0]["models"] = saved_models
        # 合并后应保留历史统计
        entries = pool.entries
        assert len(entries) >= 1
        m1_entries = [e for e in entries if e.model == "m1"]
        assert len(m1_entries) >= 1
        assert m1_entries[0].total_requests == 50


class TestConfigIntegration:
    """ModelPool 参数从 EngineConfig 读取的集成测试。"""

    def test_config_overrides_fail_threshold(self):
        """EngineConfig 中的 model_pool_fail_threshold 覆盖默认值。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_fail_threshold=5)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            pool = ModelPool()
            assert pool._fail_threshold == 5
        finally:
            cfg_mod._CONFIG = original

    def test_config_overrides_cooldown_base(self):
        """EngineConfig 中的 model_pool_cooldown_base 覆盖默认值。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_cooldown_base=120.0)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            pool = ModelPool()
            assert pool._cooldown_base == 120.0
        finally:
            cfg_mod._CONFIG = original

    def test_config_overrides_cooldown_cap(self):
        """EngineConfig 中的 model_pool_cooldown_cap 覆盖默认值。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_cooldown_cap=3600.0)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            pool = ModelPool()
            assert pool._cooldown_cap == 3600.0
        finally:
            cfg_mod._CONFIG = original

    def test_config_overrides_recover_threshold(self):
        """EngineConfig 中的 model_pool_recover_threshold 覆盖默认值。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_recover_threshold=5)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            pool = ModelPool()
            assert pool._recover_threshold == 5
        finally:
            cfg_mod._CONFIG = original

    def test_config_overrides_refresh_interval(self):
        """EngineConfig 中的 model_pool_refresh_interval 覆盖默认值。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_refresh_interval=600.0)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            pool = ModelPool()
            assert pool._refresh_interval == 600.0
        finally:
            cfg_mod._CONFIG = original

    def test_env_var_overrides_config_refresh_interval(self):
        """环境变量 YZT_MODEL_POOL_REFRESH_INTERVAL 优先级高于 EngineConfig。"""
        from auto_evolve.engine.config import EngineConfig
        cfg = EngineConfig(model_pool_refresh_interval=600.0)
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = cfg
        try:
            with patch.dict(os.environ, {"YZT_MODEL_POOL_REFRESH_INTERVAL": "900"}):
                pool = ModelPool()
                assert pool._refresh_interval == 900.0
        finally:
            cfg_mod._CONFIG = original

    def test_defaults_without_config(self):
        """无 EngineConfig 时使用类默认值。"""
        from auto_evolve.engine import config as cfg_mod
        original = cfg_mod._CONFIG
        cfg_mod._CONFIG = None
        try:
            pool = ModelPool()
            assert pool._fail_threshold == ModelPool.FAIL_THRESHOLD
            assert pool._cooldown_base == ModelPool.COOLDOWN_BASE
            assert pool._cooldown_cap == ModelPool.COOLDOWN_CAP
            assert pool._recover_threshold == ModelPool.RECOVER_THRESHOLD
            assert pool._refresh_interval == ModelPool.REFRESH_INTERVAL
        finally:
            cfg_mod._CONFIG = original


class TestRefreshAndSwitch:
    """refresh_and_switch_model 辅助函数测试。"""

    def test_no_switch_when_model_unchanged(self):
        """当前模型与池中类型一致时不切换。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        pool = ModelPool()
        entry = ModelEntry(base_url="http://a", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]
        pool._current_entry = entry

        llm = MagicMock()
        llm.base_url = "http://a"
        llm.model = "m1"
        adapter = MagicMock()

        with patch.object(pool, "refresh"), \
             patch.object(pool, "acquire", return_value=entry):
            refresh_and_switch_model(pool, llm, adapter)
        llm.switch_model.assert_not_called()
        adapter.probe_model.assert_not_called()

    def test_switch_when_model_differs(self):
        """当前模型与池中最佳不同时触发切换。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        pool = ModelPool()
        e1 = ModelEntry(base_url="http://a", model="m1", provider="p1", priority=1)
        e1.health = ModelHealth.HEALTHY
        e2 = ModelEntry(base_url="http://b", model="m2", provider="p2", priority=0)
        e2.health = ModelHealth.HEALTHY
        pool._entries = [e1, e2]
        pool._current_entry = e2  # acquire 返回 e2

        llm = MagicMock()
        llm.base_url = "http://a"
        llm.model = "m1"
        adapter = MagicMock()

        with patch.object(pool, "refresh"), \
             patch.object(pool, "acquire", return_value=e2):
            refresh_and_switch_model(pool, llm, adapter)
        llm.switch_model.assert_called_once_with("http://b", "m2", "")
        adapter.probe_model.assert_called_once()

    def test_no_probe_when_adapter_none(self):
        """adapter 为 None 时不探测。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        pool = ModelPool()
        e1 = ModelEntry(base_url="http://a", model="m1", provider="p1", priority=0)
        e1.health = ModelHealth.HEALTHY
        e2 = ModelEntry(base_url="http://b", model="m2", provider="p2", priority=1)
        e2.health = ModelHealth.HEALTHY
        pool._entries = [e1, e2]
        pool._current_entry = e2

        llm = MagicMock()
        llm.base_url = "http://a"
        llm.model = "m1"

        with patch.object(pool, "refresh"), \
             patch.object(pool, "acquire", return_value=e2):
            refresh_and_switch_model(pool, llm, None)
        llm.switch_model.assert_called_once()

    def test_probe_exception_suppressed(self):
        """probe_model 异常被默认吞掉。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        pool = ModelPool()
        e1 = ModelEntry(base_url="http://a", model="m1", provider="p1", priority=0)
        e1.health = ModelHealth.HEALTHY
        e2 = ModelEntry(base_url="http://b", model="m2", provider="p2", priority=1)
        e2.health = ModelHealth.HEALTHY
        pool._entries = [e1, e2]
        pool._current_entry = e2

        llm = MagicMock()
        llm.base_url = "http://a"
        llm.model = "m1"
        adapter = MagicMock()
        adapter.probe_model.side_effect = RuntimeError("probe failed")

        with patch.object(pool, "refresh"), \
             patch.object(pool, "acquire", return_value=e2):
            refresh_and_switch_model(pool, llm, adapter)
        llm.switch_model.assert_called_once()

    def test_noop_when_pool_none(self):
        """pool 为 None 时静默返回。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        llm = MagicMock()
        adapter = MagicMock()
        refresh_and_switch_model(None, llm, adapter)
        llm.switch_model.assert_not_called()

    def test_noop_when_llm_none(self):
        """llm 为 None 时静默返回。"""
        from auto_evolve.engine.model_pool import refresh_and_switch_model
        pool = ModelPool()
        refresh_and_switch_model(pool, None, None)


class TestRecoveryAutoSave:
    """report_ok 状态恢复时自动保存测试。"""

    def test_auto_save_on_degraded_to_healthy(self, tmp_path):
        """DEGRADED→HEALTHY 恢复时触发自动保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.DEGRADED
        entry.consecutive_successes = pool._recover_threshold - 1
        pool._entries = [entry]

        pool.report_ok(entry)
        # DEGRADED→HEALTHY 转换应触发 _auto_save
        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()
        import json
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["entries"][0]["health"] == "healthy"

    def test_no_auto_save_on_normal_ok(self, tmp_path):
        """HEALTHY 模型 report_ok（非状态转换）不触发保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        pool.report_ok(entry)
        # HEALTHY→HEALTHY 不触发 _auto_save
        state_file = tmp_path / "model_pool_state.json"
        assert not state_file.exists()


class TestPeriodicAutoSave:
    """report_ok 周期性自动保存测试。"""

    def test_periodic_save_triggers_at_interval(self, tmp_path):
        """连续 report_ok 达到 _save_interval 次时触发自动保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 3
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        for _ in range(3):
            pool.report_ok(entry)

        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()

    def test_periodic_save_counter_resets_after_save(self, tmp_path):
        """保存后计数器归零，需再达阈值才再次保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 3
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        # 达到阈值 → 保存，计数器归零
        for _ in range(3):
            pool.report_ok(entry)
        assert pool._request_count == 0


    def test_periodic_save_not_triggered_before_interval(self, tmp_path):
        """未达保存间隔时不触发自动保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 5
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        for _ in range(4):
            pool.report_ok(entry)

        state_file = tmp_path / "model_pool_state.json"
        assert not state_file.exists()
        assert pool._request_count == 4

    def test_periodic_save_skipped_on_state_transition(self, tmp_path):
        """状态转换时不递增周期计数器（转换本身已触发保存）。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 2
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.DEGRADED
        entry.consecutive_successes = pool._recover_threshold - 1
        pool._entries = [entry]

        # DEGRADED→HEALTHY 转换 → saved_by_transition，计数器不递增
        pool.report_ok(entry)
        assert pool._request_count == 0

    def test_config_overrides_save_interval(self):
        """EngineConfig 覆盖默认保存间隔。"""
        pool = ModelPool()
        pool._config_save_interval = 100
        assert pool._save_interval == 100

    def test_default_save_interval(self):
        """默认保存间隔为类常量 SAVE_INTERVAL。"""
        pool = ModelPool()
        assert pool._save_interval == ModelPool.SAVE_INTERVAL

    def test_env_var_overrides_save_interval(self, monkeypatch):
        """环境变量覆盖保存间隔。"""
        monkeypatch.setenv("YZT_MODEL_POOL_SAVE_INTERVAL", "25")
        pool = ModelPool()
        assert pool._save_interval == 25

    def test_status_includes_request_count_and_save_interval(self):
        """status() 输出包含 request_count 和 save_interval 字段。"""
        pool = ModelPool()
        pool._request_count = 7
        pool._config_save_interval = 20
        s = pool.status()
        assert s["request_count"] == 7
        assert s["save_interval"] == 20

    def test_report_fail_degraded_increments_counter(self, tmp_path):
        """report_fail DEGRADED 降级时递增周期性保存计数器。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 3
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        # 第1次失败 → DEGRADED（无状态转换保存），计数器递增
        pool.report_fail(entry)
        assert pool._request_count == 1
        assert entry.health == ModelHealth.DEGRADED

    def test_report_fail_failed_transition_skips_counter(self, tmp_path):
        """report_fail FAILED 转换时不递增周期性计数器（已触发保存）。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 3
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.HEALTHY
        pool._entries = [entry]

        # 连续失败：前2次走 DEGRADED 路径（计数器+1），第3次走 FAILED 路径（跳过）
        for _ in range(pool._fail_threshold):
            pool.report_fail(entry)
        assert pool._request_count == 2  # 仅 DEGRADED 路径递增
        assert entry.health == ModelHealth.FAILED

    def test_report_fail_periodic_save_at_interval(self, tmp_path):
        """report_fail DEGRADED 路径达到阈值触发周期性保存。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._config_save_interval = 2
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        entry.health = ModelHealth.DEGRADED  # 已是 DEGRADED，不会再次降级
        pool._entries = [entry]

        # DEGRADED→DEGRADED：计数器递增
        pool.report_fail(entry)
        assert pool._request_count == 1

        # 第2次 → 达到阈值，保存
        pool.report_fail(entry)
        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()
        assert pool._request_count == 0


class TestRequestCountPersistence:
    """_request_count 跨重启持久化：save_state/load_state 保留周期性计数器。"""

    def test_save_state_includes_request_count(self, tmp_path):
        """save_state 应将 _request_count 写入状态文件。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool._request_count = 37
        pool.save_state()

        state_file = tmp_path / "model_pool_state.json"
        assert state_file.exists()
        import json
        state = json.loads(state_file.read_text(encoding="utf-8"))
        assert state["request_count"] == 37
        assert state["version"] == 2

    def test_load_state_restores_request_count(self, tmp_path):
        """load_state 应从状态文件恢复 _request_count。"""
        import json
        state = {
            "version": 2,
            "saved_at": 0.0,
            "entries": [],
            "request_count": 42,
        }
        state_file = tmp_path / "model_pool_state.json"
        state_file.write_text(json.dumps(state), encoding="utf-8")

        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool.load_state()
        assert pool._request_count == 42

    def test_load_state_v1_defaults_request_count_to_zero(self, tmp_path):
        """load_state 兼容 v1 格式（无 request_count 字段），默认归零。"""
        import json
        state = {
            "version": 1,
            "saved_at": 0.0,
            "entries": [],
        }
        state_file = tmp_path / "model_pool_state.json"
        state_file.write_text(json.dumps(state), encoding="utf-8")

        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        pool.load_state()
        assert pool._request_count == 0

    def test_request_count_survives_save_load_cycle(self, tmp_path):
        """完整 save→load 周期后 _request_count 应保持一致。"""
        pool = ModelPool()
        pool._data_dir = str(tmp_path)
        entry = ModelEntry(base_url="http://test", model="m1", provider="p1", priority=0)
        pool._entries = [entry]
        pool._request_count = 25
        pool.save_state()

        # 新实例加载
        pool2 = ModelPool()
        pool2._data_dir = str(tmp_path)
        pool2.load_state()
        assert pool2._request_count == 25